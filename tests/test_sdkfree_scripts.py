"""The sdk-free shell entry points' arg translation.

cc.sh composes the clang invocation for the no-Xcode iPhoneOS sysroot;
swiftc.sh compiles and links one Swift program against the built stdlib
resource dir (with the libswift* link list and the overlay IMPORTS gate);
chk-undef.sh is the link-stub coverage gate over llvm-nm's undefined
symbols. Each is driven end to end with stub tools on PATH."""
import os
import stat
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


def path_without(tool: str, path: str, shadow_root: Path) -> str:
    """PATH with `tool` unresolvable but everything else still found.

    Dropping each directory that holds `tool` is not enough where the toolchain
    lives in /usr/bin next to bash, sed and the rest (Arch's swift-bin): such a
    directory is replaced by a shadow one that links all of its entries but `tool`.
    """
    out = []
    for i, d in enumerate(p for p in path.split(os.pathsep) if p):
        src = Path(d)
        if not (src / tool).exists():
            out.append(d)
            continue
        shadow = shadow_root / f"path-without-{tool}-{i}"
        shadow.mkdir(parents=True, exist_ok=True)
        for entry in src.iterdir():
            if entry.name != tool and not (shadow / entry.name).exists():
                (shadow / entry.name).symlink_to(entry)
        out.append(str(shadow))
    return os.pathsep.join(out)

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT / "sdk-free/cc.sh"
SWIFTC = ROOT / "sdk-free/swiftc.sh"
CHKUNDEF = ROOT / "sdk-free/swift/chk-undef.sh"


def stub(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def env(**over):
    e = dict(os.environ)
    e.update(over)
    return e


class CcSh(unittest.TestCase):
    def test_target_sysroot_and_minimum_from_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "clang.log"
            stub(tmp / "clang", f"""#!/usr/bin/env bash
[ "${{1:-}}" = -print-resource-dir ] && {{ echo /resdir; exit 0; }}
echo "$@" >> {log}
""")
            sysroot = tmp / "sysroot"
            sysroot.mkdir()
            base = env(NOSDK_SYSROOT=str(sysroot), SDKFREE_CLANG=str(tmp / "clang"))
            r = subprocess.run(["bash", str(CC), "-c", "main.m", "-o", "main.o"],
                               env=base, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            line = log.read_text().strip()
            self.assertIn("-target arm64-apple-ios17.0", line)
            self.assertIn(f"-isysroot {sysroot}", line)
            self.assertIn(f"-isystem {sysroot}/usr/include", line)
            self.assertIn("-isystem /resdir/include", line)
            self.assertIn(f"-iframework {sysroot}/System/Library/Frameworks", line)
            self.assertIn("-fobjc-arc", line)
            self.assertTrue(line.endswith("-c main.m -o main.o"))
            log.unlink()
            r = subprocess.run(["bash", str(CC), "x.m"],
                               env={**base, "NOSDK_MIN": "15.0",
                                    "FLUTTER_FW_DIR": "/fw/dir"},
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            line = log.read_text().strip()
            self.assertIn("-target arm64-apple-ios15.0", line)
            self.assertIn("-F/fw/dir", line)


class SwiftcSh(unittest.TestCase):
    def _rig(self, tmp):
        home = tmp / "sdkfree"
        tc = tmp / "tc"
        for d in (home / "swift/res/iphoneos/Swift.swiftmodule",
                  home / "toolset", tc / "bin"):
            d.mkdir(parents=True)
        log = tmp / "calls.log"
        stub(tc / "bin/swiftc", f'#!/usr/bin/env bash\necho "swiftc $@" >> {log}\n')
        stub(home / "toolset/ld64.lld", f"""#!/usr/bin/env bash
echo "lld $@" >> {log}
while [ $# -gt 0 ]; do [ "$1" = -o ] && {{ echo x > "$2"; break; }}; shift; done
""")
        return home, log, env(SDKFREE_HOME=str(home),
                              PATH=f"{tc / 'bin'}:{os.environ['PATH']}")

    def test_compiles_links_and_names_the_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            home, log, e = self._rig(tmp)
            r = subprocess.run(["bash", str(SWIFTC), "-Onone", "-o", "Hello-App",
                                "main.swift"], env=e, capture_output=True,
                               text=True, cwd=tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("built Hello-App", r.stdout)
            calls = log.read_text()
            self.assertIn("-Onone", calls)
            self.assertIn("-target arm64-apple-ios17.0", calls)
            self.assertIn(f"-resource-dir {home}/swift/res", calls)
            self.assertIn("-module-name Hello_App", calls)
            self.assertIn("-emit-object", calls)
            self.assertIn("main.swift", calls)
            self.assertIn("-lswiftCore", calls)
            self.assertIn("-lswiftSwiftOnoneSupport", calls)
            self.assertTrue((tmp / "Hello-App").exists())

    def test_overlay_imports_only_when_foundation_module_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            home, log, e = self._rig(tmp)
            (home / "swift/res/iphoneos/Foundation.swiftmodule").mkdir(parents=True)
            (home / "swift/res/iphoneos/Foundation.swiftmodule"
             / "arm64-apple-ios.swiftmodule").write_text("")
            r = subprocess.run(["bash", str(SWIFTC), "-o", "App", "m.swift"],
                               env=e, capture_output=True, text=True, cwd=tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            calls = log.read_text()
            self.assertIn(f"-I {home}/swift/darwin/usr/include", calls)
            self.assertIn(f"-F {home}/swift/sdkm/Frameworks", calls)
            self.assertIn("-fapinotes-modules", calls)
            self.assertNotIn("-lswiftSwiftOnoneSupport", calls)

    def test_refuses_without_modules_or_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            home, _, e = self._rig(tmp)
            r = subprocess.run(["bash", str(SWIFTC), "-o", "App"],
                               env=e, capture_output=True, text=True, cwd=tmp)
            self.assertEqual(r.returncode, 2)
            self.assertIn("usage:", r.stderr)
            r = subprocess.run(["bash", str(SWIFTC), "-o", "App", "m.swift"],
                               env={**e, "SDKFREE_HOME": str(tmp / "empty")},
                               capture_output=True, text=True, cwd=tmp)
            self.assertEqual(r.returncode, 1)
            self.assertIn("build-stdlib.sh", r.stderr)


class ChkUndef(unittest.TestCase):
    def test_lists_symbols_the_tbd_stubs_do_not_cover(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            home, tc = tmp / "sdkfree", tmp / "tc"
            (home / "iPhoneOS.sdk/System/Library/Frameworks/UIKit.framework"
             ).mkdir(parents=True)
            (home / "iPhoneOS.sdk/usr/lib").mkdir(parents=True)
            (tc / "bin").mkdir(parents=True)
            sr = home / "iPhoneOS.sdk"
            (sr / "System/Library/Frameworks/UIKit.framework/UIKit.tbd"
             ).write_text("NSObject\n_UIApplicationMain\n")
            (sr / "usr/lib/libSystem.tbd").write_text("_malloc\n")
            stub(tc / "bin/swiftc", "#!/usr/bin/env bash\ntrue\n")
            stub(tc / "bin/llvm-nm",
                 "#!/usr/bin/env bash\n"
                 "printf '%s\\n' ' U _OBJC_CLASS_$_NSObject' "
                 "' U _UIApplicationMain' ' U _NSWeirdPrivate'\n")
            e = env(SDKFREE_HOME=str(home),
                    PATH=f"{tc / 'bin'}:{os.environ['PATH']}")
            r = subprocess.run(["bash", str(CHKUNDEF), "obj.o"],
                               env=e, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("MISSING _NSWeirdPrivate", r.stdout)
            self.assertNotIn("MISSING NSObject", r.stdout)
            self.assertIn("checked 3 symbols, missing 1", r.stdout)
            (sr / "usr/lib/libSystem.tbd").write_text("_NSWeirdPrivate\n")
            r = subprocess.run(["bash", str(CHKUNDEF), "obj.o"],
                               env=e, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertIn("missing 0", r.stdout)


class RnccSh(unittest.TestCase):
    def test_libcxx_first_and_objc_arc(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "clang.log"
            stub(tmp / "clang", f"""#!/usr/bin/env bash
[ "${{1:-}}" = -print-resource-dir ] && {{ echo /resdir; exit 0; }}
echo "$@" >> {log}
""")
            e = env(SDKFREE_CLANG=str(tmp / "clang"),
                    SDKFREE_HOME="/sdkfree",
                    NOSDK_SYSROOT="/sysroot",
                    NOSDK_MIN="15.0",
                    NOSDK_SHIM="/rnshim")
            r = subprocess.run(
                ["bash", str(ROOT / "sdk-free/react-native/rncc.sh"),
                 "-c", "App.mm", "-o", "App.o"],
                env=e, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            args = log.read_text().split()
            self.assertEqual(args[:4],
                             ["-target", "arm64-apple-ios15.0",
                              "-isysroot", "/sysroot"])
            self.assertIn("-nostdinc", args)
            # the RN difference from cc.sh: libc++ headers and the shim dir
            self.assertLess(args.index("-I"), args.index("-isystem"))
            self.assertIn("/usr/include/c++/v1", args)
            self.assertIn("/rnshim", args)
            self.assertIn("/resdir/include", args)
            self.assertIn("-fobjc-arc", args)
            self.assertIn("-fobjc-runtime=ios-15.0", args)
            self.assertIn("-fno-modules", args)
            self.assertEqual(args[-4:], ["-c", "App.mm", "-o", "App.o"])


class RnJs(unittest.TestCase):
    def test_metro_hermesc_codegen_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            app, out = tmp / "RNProbe", tmp / "out"
            app.mkdir()
            npx_log, node_log = tmp / "npx.log", tmp / "node.log"
            bin = tmp / "bin"
            bin.mkdir()
            stub(bin / "npx", f"""#!/usr/bin/env bash
echo "$@" >> {npx_log}
out=
while [ $# -gt 0 ]; do [ "$1" = --bundle-output ] && {{ out=$2; shift 2; continue; }}; shift; done
[ -n "$out" ] && printf 'bundle' > "$out"
""")
            stub(bin / "hermesc", """#!/usr/bin/env bash
out=
while [ $# -gt 0 ]; do [ "$1" = -out ] && { out=$2; shift 2; continue; }; shift; done
printf 'hbc' > "$out"
""")
            stub(bin / "node", f'#!/usr/bin/env bash\necho "$@" >> {node_log}\n')
            e = env(PATH=f"{bin}:{os.environ['PATH']}",
                    HERMESC=str(bin / "hermesc"))
            r = subprocess.run(
                ["bash", str(ROOT / "sdk-free/react-native/rn-js.sh"),
                 str(app), str(out)],
                env=e, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            for tok in ("react-native", "bundle", "--platform", "ios",
                        "--dev", "false", "--entry-file", "index.js"):
                self.assertIn(tok, npx_log.read_text().split())
            self.assertTrue((out / "main.jsbundle").exists())
            self.assertTrue((out / "main.hbc").exists())
            # codegen runs inside the app dir against $OUT/codegen
            node_args = node_log.read_text().split()
            self.assertIn("generate-codegen-artifacts.js",
                          " ".join(node_args))
            self.assertIn(str(out / "codegen"), node_args)

    def test_missing_args_refused(self):
        r = subprocess.run(
            ["bash", str(ROOT / "sdk-free/react-native/rn-js.sh")],
            capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)


class BuildStdlib(unittest.TestCase):
    """The six-stage stdlib module build over a stub git + stub swiftc and a
    fabricated Swift source tree."""

    def _rig(self, tmp):
        """Fixture: template source trees, a git stub that clones them, a
        swiftc stub that emits modules. Returns (env, home, res, log)."""
        tmp = Path(tmp)
        tpl = tmp / "tpl-swift"
        core = tpl / "stdlib/public/core"
        core.mkdir(parents=True)
        for n in ("Array.swift", "Sort.swift", "SIMDVector.swift",
                  "SIMDIntegerConcreteOperations.swift.gyb",
                  "SIMDFloatConcreteOperations.swift.gyb",
                  "SIMDMaskConcreteOperations.swift.gyb",
                  "SIMDVectorTypes.swift.gyb"):
            (core / n).write_text("// " + n)
        (core / "CMakeLists.txt").write_text(
            'NORMAL "Array.swift"\nNORMAL "Sort.swift"\n')
        conc = tpl / "stdlib/public/Concurrency"
        (conc / "InternalShims").mkdir(parents=True)
        (conc / "Task.swift").write_text("// task")
        (conc / "CMakeLists.txt").write_text("Task.swift\n")
        (tpl / "stdlib/cmake/modules").mkdir(parents=True)
        (tpl / "stdlib/cmake/modules/SwiftSource.cmake").write_text("")
        (tpl / "utils").mkdir(parents=True)
        (tpl / "utils/gyb.py").write_text(
            "import sys, shutil\n"
            "shutil.copy(sys.argv[-1], sys.argv[sys.argv.index('-o')+1])\n")
        (tpl / "utils/availability-macros.def").write_text(
            "SwiftStdlib 5.0:macOS 10.14.4\n")
        tplsp = tmp / "tpl-sp"
        (tplsp / "Sources/_RegexParser").mkdir(parents=True)
        (tplsp / "Sources/_RegexParser/r.swift").write_text("// r")
        (tplsp / "Sources/_StringProcessing").mkdir(parents=True)
        (tplsp / "Sources/_StringProcessing/s.swift").write_text("// s")

        bin = tmp / "bin"
        bin.mkdir()
        log = tmp / "swiftc.log"
        stub(bin / "swiftc", f"""#!/usr/bin/env bash
if [ "${{1:-}}" = --version ]; then
  echo 'Swift version 6.4 (swift-6.4.0-RELEASE)'; exit 0
fi
echo "$@" >> {log}
out=; prev=
for a in "$@"; do [ "$prev" = -emit-module-path ] && out=$a; prev=$a; done
[ -n "$out" ] && printf 'module' > "$out"
""")
        stub(bin / "git", f"""#!/usr/bin/env bash
for a in "$@"; do
  case "$a" in
    ls-remote) exit 0 ;;
    sparse-checkout) exit 0 ;;
    clone) ;;
  esac
done
dest="${{!#}}"
mkdir -p "$(dirname "$dest")"
case "$*" in
  *string-processing*) cp -a {tplsp} "$dest" ;;
  *) cp -a {tpl} "$dest" ;;
esac
""")
        home = tmp / "sdkfree"
        (home / "iPhoneOS.sdk/usr/lib/swift").mkdir(parents=True)
        res = home / "swift/res"
        e = env(PATH=f"{bin}:{os.environ['PATH']}",
                SDKFREE_HOME=str(home))
        return e, home, res, log

    def test_builds_all_five_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, home, res, log = self._rig(tmp)
            r = subprocess.run(
                ["bash", str(ROOT / "sdk-free/swift/build-stdlib.sh")],
                env=e, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            for m in ("Swift", "SwiftOnoneSupport", "_Concurrency",
                      "_RegexParser", "_StringProcessing"):
                mod = res / f"iphoneos/{m}.swiftmodule/arm64-apple-ios.swiftmodule"
                self.assertTrue(mod.exists(), m)
            calls = log.read_text()
            self.assertIn("-module-name Swift", calls)
            self.assertIn("-parse-stdlib", calls)
            self.assertIn(f"-sdk {home}/iPhoneOS.sdk", calls)
            self.assertIn("-target arm64-apple-ios17.0", calls)
            self.assertIn("-enable-library-evolution", calls)
            self.assertIn("Swift modules for arm64-apple-ios17.0", r.stdout)

    def test_no_swiftc_on_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, home, res, _ = self._rig(tmp)
            e["PATH"] = path_without("swiftc", "/usr/bin:/bin", Path(tmp))
            r = subprocess.run(
                ["bash", str(ROOT / "sdk-free/swift/build-stdlib.sh")],
                env=e, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("swiftc is not on PATH", r.stderr)

    def test_no_runtime_stubs_in_sysroot(self):
        with tempfile.TemporaryDirectory() as tmp:
            e, home, res, _ = self._rig(tmp)
            shutil.rmtree(home / "iPhoneOS.sdk/usr/lib/swift")
            r = subprocess.run(
                ["bash", str(ROOT / "sdk-free/swift/build-stdlib.sh")],
                env=e, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("no Swift runtime stubs", r.stderr)


if __name__ == "__main__":
    unittest.main()
