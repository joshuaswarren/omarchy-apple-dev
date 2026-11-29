"""End-to-end coverage of sdk-free/swift/overlays.sh over stub tools.

overlays.sh is a six-stage orchestration: it clones pinned apple-oss-distributions
plus the swift-5.3 sparse tree, assembles a Darwin C include tree, writes framework
module maps over the sysroot, gyb-generates the 5.3 platform sources, then runs one
swiftc -emit-module per overlay module (ObjectiveC, Darwin, Dispatch, CoreGraphics,
Foundation) and installs each module into both $RES/iphoneos and $OUT/ovl.

Every external tool is a stub on PATH: git fabricates the clone trees, cmake+make
produce the AvailabilityVersions install, swiftc writes -emit-module-path output,
and python3 no-ops the in-repo helpers (overlay-fix-headers.py,
overlay-apinotes.py, mk-foundation-src.py — each covered directly in
test_sdkfree_helpers.py; here only the .sh-side orchestration is asserted).
The Foundation module is pre-seeded so the heavy mk-foundation-src path is out of
this test's scope; the other four modules exercise build_module/install_module.
"""

import os
import stat
import sys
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

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "sdk-free" / "swift" / "overlays.sh"

TAG = "swift-6.4.0-RELEASE"


def w(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def stub(path: Path, text: str) -> None:
    w(path, text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def make_bin(bin_dir: Path, swiftc_log: Path) -> None:
    """Stub git, cmake, make, python3, swiftc."""
    # git: ls-remote ok; clone fabricates each repo's minimal tree; -C / sparse-checkout noop.
    stub(bin_dir / "git", """#!/bin/sh
for a in "$@"; do last=$a; done
case " $*" in
  *" ls-remote "*) exit 0 ;;
  *" sparse-checkout "*) exit 0 ;;
esac
if [ "$1" = "-C" ]; then exit 0; fi
if [ "$1" = "clone" ]; then
  dest=$last
  for a in "$@"; do case $a in http*) url=$a;; esac; done
  repo=$(basename "${url%.git}")
  mkdir -p "$dest"
  sh "$FAB_HOME/fab.sh" "$repo" "$dest"
  exit 0
fi
exit 0
""")
    # cmake: produce the AvailabilityVersions DSTROOT the script copies.
    stub(bin_dir / "cmake", """#!/bin/sh
av=
for a in "$@"; do case $a in -DDSTROOT=*) av=${a#-DDSTROOT=};; esac; done
mkdir -p "$av/usr/include/os"
echo '/* stub Availability.h */' > "$av/usr/include/Availability.h"
printf '#define __API_AVAILABLE_PLATFORM_ios(x) ios,introduced=x\\n' > "$av/usr/include/AvailabilityInternal.h"
echo '/* stub os availability */' > "$av/usr/include/os/availability.h"
exit 0
""")
    stub(bin_dir / "make", "#!/bin/sh\nexit 0\n")
    # python3: gyb writes -o output; in-repo helpers are noops (unit-tested elsewhere).
    stub(bin_dir / "python3", """#!/bin/sh
out=
prev=
for a in "$@"; do
  case $prev in -o) out=$a;; esac
  prev=$a
done
case " $* " in
  *" gyb.py "*) [ -n "$out" ] && printf '// gyb-stub\\n' > "$out" ;;
  *" overlay-fix-headers.py "*|*" overlay-apinotes.py "*|*" mk-foundation-src.py "*) echo "stub-helper" ;;
esac
exit 0
""")
    # swiftc: --version prints the tag; otherwise record argv and write -emit-module-path.
    stub(bin_dir / "swiftc", """#!/bin/sh
if [ "$1" = "--version" ]; then
  echo "Apple Swift version 6.4 (swift-6.4.0-RELEASE)"
  exit 0
fi
printf '%s\\n' "$@" >> __LOG__
prev=
for a in "$@"; do
  case $prev in -emit-module-path)
    printf 'module %s\\n' "$a" > "$a"
    printf 'doc %s\\n' "$a" > "${a%.swiftmodule}.swiftdoc"
  ;; esac
  prev=$a
done
exit 0
""".replace("__LOG__", shq(swiftc_log)))


def shq(p: Path) -> str:
    return "'%s'" % str(p)


def fabricate_repo(repo: str, dest: Path) -> None:
    """Minimal per-repo trees for the OSS clone list and the S53 sparse clone."""
    d = dest
    if repo == "Libc":
        (d / "include").mkdir(parents=True)
    elif repo == "xnu":
        for sub in ("bsd/machine", "bsd/arm", "bsd/net", "bsd/netinet", "bsd/netinet6",
                    "bsd/uuid", "osfmk/mach", "osfmk/mach_debug", "osfmk/arm",
                    "libkern/libkern", "libkern/os", "libsyscall/mach/mach",
                    "libsyscall/wrappers/spawn"):
            (d / sub).mkdir(parents=True, exist_ok=True)
        w(d / "osfmk/arm/arch.h", "/* arch */\n")
        w(d / "libsyscall/wrappers/gethostuuid.h", "/* uuid */\n")
        w(d / "libsyscall/wrappers/spawn/spawn.h", "/* spawn */\n")
        w(d / "bsd/sys/types.h", "#define USE_CLANG_TYPES 1\n")
        stub(d / "bsd/sys/make_symbol_aliasing.sh",
             "#!/bin/sh\nprintf '/* aliasing */\\n' > \"$2\"\n")
        stub(d / "bsd/sys/make_posix_availability.sh",
             "#!/bin/sh\nprintf '/* posix avail */\\n' > \"$1\"\n")
    elif repo == "libpthread":
        w(d / "include/pthread.h", "/* pthread */\n")
    elif repo == "libplatform":
        w(d / "include/_simple.h", "/* plat */\n")
    elif repo == "libclosure":
        w(d / "Block.h", "/* block */\n")
    elif repo == "libmalloc":
        w(d / "include/malloc/malloc.h", "/* malloc */\n")
    elif repo == "CarbonHeaders":
        for h in ("Availability.h", "AvailabilityInternal.h", "AvailabilityMacros.h",
                  "ConditionalMacros.h", "Endian.h"):
            w(d / h, "/* %s */\n" % h)
        w(d / "MacTypes.h",
          "typedef unsigned char                   Boolean;\ntypedef short OSErr;\n")
    elif repo == "AvailabilityVersions":
        (d / "src").mkdir(parents=True)
    elif repo == "Libm":
        w(d / "Source/ARM/math.h", "/* arm math */\n")
        w(d / "Source/complex.h", "/* complex */\n")
    elif repo == "libdispatch":
        w(d / "dispatch/dispatch.h", "/* dispatch */\n")
        w(d / "dispatch/Dispatch.apinotes", "Name: Dispatch\n")
        for h in ("object.h", "workgroup.h", "workgroup_base.h", "workgroup_object.h",
                  "workgroup_interval.h", "workgroup_parallel.h", "clock.h"):
            w(d / "os" / h, "/* %s */\n" % h)
    elif repo == "CF":
        w(d / "CoreFoundation.h",
          "#include <CoreFoundation/CFBase.h>\n#include <CoreFoundation/CFTag.h>\n")
        w(d / "CFBase.h", "/* cfbase */\n")
        w(d / "CFTag.h", "/* cftag fab */\n")
        w(d / "CFAvailability.h", "/* cfavail */\n")
        w(d / "CFBridgingExtras.h", "/* cfbridge */\n")
    elif repo == "swift":  # the S53 sparse clone
        w(d / "stdlib/public/SwiftShims/DispatchOverlayShims.h", "/* dshims */\n")
        w(d / "stdlib/public/SwiftShims/ObjectiveCOverlayShims.h", "/* oshims */\n")
        (d / "test/Inputs/clang-importer-sdk/usr/include").mkdir(parents=True)
        for g in ("stdlib/public/Platform/Darwin.swift.gyb",
                  "stdlib/public/Platform/tgmath.swift.gyb",
                  "stdlib/public/Darwin/CoreGraphics/CGFloat.swift.gyb",
                  "stdlib/public/Darwin/Foundation/NSValue.swift.gyb"):
            w(d / g, "%gyb%\n")
        w(d / "stdlib/public/Darwin/ObjectiveC/ObjectiveC.swift", "// objc\n")
        for f in ("Block", "Data", "Dispatch", "IO", "Private", "Queue", "Source", "Time"):
            w(d / ("stdlib/public/Darwin/Dispatch/%s.swift" % f), "// %s\n" % f)
        for f in ("MachError", "POSIXError", "TiocConstants"):
            w(d / "stdlib/public/Platform/%s.swift" % f, "// %s\n" % f)


def build_env(tmp: Path, *, seed_foundation: bool = True) -> dict:
    """Fabricate SDKFREE_HOME, PATH stubs, sysroot, res and the swift-src cache."""
    home = tmp / "sdkfree"
    bin_dir = tmp / "bin"
    bin_dir.mkdir(parents=True)
    log = tmp / "swiftc.log"
    fab = tmp / "fab.sh"
    stub(fab, "#!/bin/sh\n%s - \"$1\" \"$2\" <<'PYEOF'\n"
              "import sys\nsys.path.insert(0, %s)\nimport test_overlays_sh as t\n"
              "from pathlib import Path\nt.fabricate_repo(sys.argv[1], Path(sys.argv[2]))\n"
              "PYEOF\n" % (sys.executable, shq(Path(__file__).resolve().parent)))
    make_bin(bin_dir, log)

    sr = home / "iPhoneOS.sdk"
    w(sr / "usr/lib/swift/.keep", "")
    w(sr / "usr/include/objc/runtime.h", "/* objc */\n")
    for fw in ("CoreFoundation", "CoreGraphics", "QuartzCore", "UIKit",
               "UserNotifications", "CoreMedia", "Foundation"):
        w(sr / "System/Library/Frameworks" / ("%s.framework" % fw) / "Headers"
          / ("%s.h" % fw), "/* %s header */\n" % fw)

    res = home / "swift/res/iphoneos"
    w(res / "Swift.swiftmodule/arm64-apple-ios.swiftmodule", "mod\n")
    if seed_foundation:
        w(res / "Foundation.swiftmodule/arm64-apple-ios.swiftmodule", "mod\n")

    cache = home / "cache"
    w(cache / ("swift-src-" + TAG) / "utils/gyb.py", "# gyb stub target\n")

    env = os.environ.copy()
    env["SDKFREE_HOME"] = str(home)
    env["PATH"] = "%s:%s" % (bin_dir, env["PATH"])
    env["FAB_HOME"] = str(tmp)
    return env


class OverlaysSh(unittest.TestCase):
    def run_script(self, env: dict) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(SCRIPT)], env=env,
                              capture_output=True, text=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = Path(self.tmp.name)

    def test_full_run_four_modules(self):
        env = build_env(self.t)
        r = self.run_script(env)
        self.assertEqual(r.returncode, 0, r.stderr[:3000])
        home = self.t / "sdkfree"
        out = home / "swift"
        res = home / "swift/res/iphoneos"
        dinc = out / "darwin/usr/include"

        self.assertTrue((out / "darwin/.done").exists())
        self.assertTrue((out / "sdkm/.done").exists())
        self.assertIn("darwin include tree:", r.stdout)
        self.assertIn("sdkm ready:", r.stdout)
        self.assertIn("Swift overlay modules for arm64-apple-ios17.0", r.stdout)

        # Darwin include tree transforms (the script's own logic).
        mactypes = (dinc / "MacTypes.h").read_text()
        self.assertIn("typedef _Bool", mactypes)
        self.assertNotIn("unsigned char                   Boolean", mactypes)
        types = (dinc / "sys/types.h").read_text()
        self.assertIn("#define USE_CLANG_TYPES 0", types)
        av_int = (dinc / "AvailabilityInternal.h").read_text()
        self.assertIn("__API_AVAILABLE_PLATFORM_xros", av_int)
        self.assertEqual((dinc / "module.modulemap").read_text(),
                         (ROOT / "sdk-free/swift/overlay/modulemap.darwin").read_text())
        self.assertTrue((dinc / "Dispatch.apinotes").exists())
        self.assertTrue((dinc / "objc/runtime.h").exists())

        # sdkm: per-framework module maps + ovlshims map.
        sdkm = out / "sdkm"
        fmap = sdkm / "Frameworks/Foundation.framework/Modules/module.modulemap"
        self.assertIn("framework module Foundation [system]", fmap.read_text())
        self.assertIn('umbrella header "Foundation.h"', fmap.read_text())
        fnd_h = (sdkm / "Frameworks/Foundation.framework/Headers/Foundation.h").read_text()
        self.assertTrue(fnd_h.startswith("#include <limits.h>"))
        cf = sdkm / "Frameworks/CoreFoundation.framework/Headers"
        self.assertIn("cftag fab", (cf / "CFTag.h").read_text())
        ovmap = (sdkm / "ovlshims/module.modulemap").read_text()
        self.assertIn("_SwiftDispatchOverlayShims", ovmap)
        self.assertIn("_SwiftObjectiveCOverlayShims", ovmap)
        self.assertIn("FoundationOverlayShimsLite.h", ovmap)

        # Stage 5: four modules built + installed into both res and ovl.
        for m in ("ObjectiveC", "Darwin", "Dispatch", "CoreGraphics"):
            self.assertTrue(
                (res / ("%s.swiftmodule" % m) / "arm64-apple-ios.swiftmodule").exists(), m)
            self.assertTrue(
                (out / "ovl" / ("%s.swiftmodule" % m)
                 / "arm64-apple-ios.swiftmodule").exists(), m)
        log = (self.t / "swiftc.log").read_text()
        self.assertIn("-module-name", log)
        # Pre-seeded Foundation module keeps its seed content: the gate skipped it.
        self.assertEqual(
            (res / "Foundation.swiftmodule/arm64-apple-ios.swiftmodule").read_text(),
            "mod\n")

        # Stage 6: SafariServices header + tbd + modulemap.
        sr = home / "iPhoneOS.sdk/System/Library/Frameworks"
        self.assertTrue((sr / "SafariServices.framework/SafariServices.tbd").exists())
        self.assertTrue((sdkm / "Frameworks/SafariServices.framework/Modules/"
                         "module.modulemap").exists())

        # Idempotent: second run skips finished stages and still exits 0.
        r2 = self.run_script(env)
        self.assertEqual(r2.returncode, 0, r2.stderr[:2000])
        self.assertNotIn("darwin include tree:", r2.stdout)

    def test_missing_swiftc_refused(self):
        env = build_env(self.t)
        (self.t / "bin/swiftc").unlink()
        # A runner may carry a real Swift toolchain: hide every swiftc on PATH
        # so "not on PATH" actually holds (and bash is still found).
        env["PATH"] = path_without("swiftc", env["PATH"], self.t)
        r = self.run_script(env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("swiftc is not on PATH", r.stderr)

    def test_missing_swift_runtime_refused(self):
        env = build_env(self.t)
        import shutil
        shutil.rmtree(self.t / "sdkfree/iPhoneOS.sdk/usr/lib/swift")
        r = self.run_script(env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("run sdk-free/setup.sh first", r.stderr)

    def test_missing_stdlib_and_swiftsrc_refused(self):
        env = build_env(self.t)
        res = self.t / "sdkfree/swift/res/iphoneos/Swift.swiftmodule"
        import shutil
        shutil.rmtree(res)
        r = self.run_script(env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("run sdk-free/swift/build-stdlib.sh first", r.stderr)

    def test_missing_swiftsrc_tree_refused(self):
        env = build_env(self.t)
        import shutil
        shutil.rmtree(self.t / "sdkfree/cache" / ("swift-src-" + TAG))
        r = self.run_script(env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("re-run sdk-free/swift/build-stdlib.sh", r.stderr)


if __name__ == "__main__":
    unittest.main()
