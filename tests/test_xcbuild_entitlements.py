"""tools/xcbuild.py signs a device build's app and app extension executables ad hoc with their CODE_SIGN_ENTITLEMENTS,
$(VAR)s resolved, as Xcode does (it writes the resolved file as TARGET_TEMP_DIR/<product>.xcent). Installers that
provision from the binary (xtool reads each executable's entitlements to register capabilities and App Groups) saw
none before, so an app that uses an App Group was installed without one.

Rows (expected results written before the code):
  1  xcent:     sign_entitlements writes the .xcent with $(AppIdentifierPrefix), $(PRODUCT_BUNDLE_IDENTIFIER) and
                $(VAR:modifier) resolved from the step's settings
  2  no tool:   without rcodesign it warns on stderr (naming the entitlements), leaves the executable as it was and
                does not fail
  3  signed:    with rcodesign the executable's signature carries the resolved entitlements (skipped without
                rcodesign; the executable is a hand-made thin arm64 Mach-O, no Apple-derived data)
  4  wired:     Gen adds the entitlements step to a device (iphoneos) app target with CODE_SIGN_ENTITLEMENTS, after the
                link and before the target's done stamp; a simulator build gets no such step
  5  emptied:   the entitlements file emptied after a signed build -> the re-sign leaves no App Group in the signature
                (rcodesign; reused derived data must not keep stale entitlements)
  6  removed:   CODE_SIGN_ENTITLEMENTS removed -> Gen still emits the step (src "") for the device app, and the re-sign
                of an executable signed with the group strips it (rcodesign)
  7  quiet:     without rcodesign and with no entitlements it is silent, unless the previous build's .xcent had
                entitlements, then it warns that they may survive; it never fails
  8  rerun:     the generated ninja reruns the sign step when CODE_SIGN_ENTITLEMENTS goes away (the step file, the
                statement's explicit input, is rewritten), and has no work to do when nothing changed (real ninja)
  9  prefix:    with DEVELOPMENT_TEAM = ABCDE12345, a target setting
                KEYCHAIN_GROUP = $(AppIdentifierPrefix)com.example.shared used as $(KEYCHAIN_GROUP) in the
                entitlements gives ABCDE12345.com.example.shared in the .xcent (the
                prefix is a setting before dependent settings are expanded and cached); with no team the prefix is
                empty and unset, as before
  10 deleted:   the configured plist deleted after a signed build, CODE_SIGN_ENTITLEMENTS unchanged -> regenerated,
                ninja reruns the sign step (the step file records that src is missing) and it fails naming the file,
                as a clean build does, instead of "no work to do" with the old .xcent and signature; a plist absent
                when generated but there when the step runs (made by a Run Script phase) is signed (real ninja)
rcodesign 0.29.0, checked by hand: `rcodesign sign` with no --entitlements-xml-file on an executable signed with
entitlements keeps them; with an empty plist it replaces them with an empty set. Hence row 5/6 pass the empty .xcent.
Mutants (each must fail its row; checked by hand when the test was written):
  M1  dump the entitlements without plist_expand -> row 1
  M2  die() when rcodesign is missing -> row 2
  M3  drop --entitlements-xml-file from the rcodesign call -> row 3
  M4  sign every app target (drop the `not b.env` and CODE_SIGNING_ALLOWED checks) -> row 4
  M5  restore `if not ents: return` before signing -> rows 5, 6, 7
  M6  pass --entitlements-xml-file only when there are entitlements -> rows 5, 6
  M7  restore `and ent` in Gen's condition (no step without CODE_SIGN_ENTITLEMENTS) -> rows 6, 8
  M8  warn whenever rcodesign is missing, entitlements or not -> row 7
  M9  Gen.step() never rewrites an existing step file -> row 8
  M10 seed the prefixes only into the step's settings (setdefault after Settings has resolved KEYCHAIN_GROUP, as in
      cd49e2b) -> row 9
  M11 seed an empty prefix when there is no DEVELOPMENT_TEAM -> row 9 (no team)
  M12 drop "src_exists" from the step file (the guard drops the deleted plist, nothing else changes) -> row 10
  M13 always make the configured plist an implicit input -> row 10 (ninja: missing and no known rule, before a
      Run Script phase could make it)
"""
import contextlib
import importlib.util
import io
import json
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("xcbuild", TOOLS / "xcbuild.py")
xcbuild = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xcbuild)

ENTITLEMENTS = {
    "application-identifier": "$(AppIdentifierPrefix)$(PRODUCT_BUNDLE_IDENTIFIER)",
    "com.apple.security.application-groups": ["group.$(PRODUCT_BUNDLE_IDENTIFIER)"],
    "keychain-access-groups": ["$(AppIdentifierPrefix)$(PRODUCT_NAME:lower)"],
}
SETTINGS = {"AppIdentifierPrefix": "ABCDE12345.", "PRODUCT_BUNDLE_IDENTIFIER": "com.example.app", "PRODUCT_NAME": "App"}
RESOLVED = {
    "application-identifier": "ABCDE12345.com.example.app",
    "com.apple.security.application-groups": ["group.com.example.app"],
    "keychain-access-groups": ["ABCDE12345.app"],
}


def segment(name, vmaddr, vmsize, fileoff, filesize, prot, sections=b"", nsects=0):
    return struct.pack("<II16sQQQQiiII", 0x19, 72 + len(sections), name, vmaddr, vmsize, fileoff, filesize,
                       prot, prot, nsects, 0) + sections


def macho():
    """Thin arm64 MH_EXECUTE, MH_PIE: __TEXT with one __text section (a `ret`), __LINKEDIT, LC_BUILD_VERSION
    (iOS 17.0 / SDK 26.0), unsigned. The same one tests/asc/appex-seal.py signs."""
    page, code_off = 0x4000, 0x1000
    sect = struct.pack("<16s16sQQIIIIIIII", b"__text", b"__TEXT", 0x100000000 + code_off, 4, code_off, 2, 0, 0,
                       0x80000400, 0, 0, 0)
    cmds = (segment(b"__TEXT", 0x100000000, page, 0, page, 5, sect, 1)
            + segment(b"__LINKEDIT", 0x100000000 + page, page, page, 16, 1)
            + struct.pack("<6I", 0x32, 24, 2, 0x00110000, 0x001A0000, 0))
    body = bytearray(struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 2, 3, len(cmds), 0x200000, 0) + cmds)
    body += b"\0" * (page - len(body))
    body[code_off:code_off + 4] = bytes.fromhex("c0035fd6")
    return bytes(body) + b"\0" * 16


class SignEntitlements(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.tmp.name
        self.src = os.path.join(base, "App.entitlements")
        with open(self.src, "wb") as f:
            plistlib.dump(ENTITLEMENTS, f)
        self.exe = os.path.join(base, "App.app", "App")
        os.makedirs(os.path.dirname(self.exe))
        with open(self.exe, "wb") as f:
            f.write(macho())
        self.step = {"src": self.src, "xcent": os.path.join(base, "tmp", "App.app.xcent"), "settings": SETTINGS,
                     "exe": self.exe, "stamp": os.path.join(base, "sign.stamp"), "rcodesign": ""}

    def tearDown(self):
        self.tmp.cleanup()

    def run_step(self, **over):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            xcbuild.sign_entitlements(dict(self.step, **over))
        return err.getvalue()

    def test_row1_xcent_resolved(self):
        self.run_step()
        with open(self.step["xcent"], "rb") as f:
            self.assertEqual(plistlib.load(f), RESOLVED)

    def test_row2_no_rcodesign_warns(self):
        err = self.run_step(rcodesign="")
        self.assertIn("warning: rcodesign is not installed", err)
        self.assertIn("com.apple.security.application-groups", err)
        with open(self.exe, "rb") as f:
            self.assertEqual(f.read(), macho())

    @unittest.skipUnless(shutil.which("rcodesign"), "rcodesign is not installed")
    def test_row3_signed_with_entitlements(self):
        self.run_step(rcodesign=shutil.which("rcodesign"))
        r = subprocess.run(["rcodesign", "print-signature-info", self.exe], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("entitlements_plist", r.stdout)
        self.assertIn("group.com.example.app", r.stdout)
        self.assertIn("ABCDE12345.com.example.app", r.stdout)

    def signature(self):
        r = subprocess.run(["rcodesign", "print-signature-info", self.exe], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    @unittest.skipUnless(shutil.which("rcodesign"), "rcodesign is not installed")
    def test_row5_emptied_plist_strips_entitlements(self):
        rc = shutil.which("rcodesign")
        self.run_step(rcodesign=rc)
        self.assertIn("group.com.example.app", self.signature())
        with open(self.src, "wb") as f:
            plistlib.dump({}, f)
        self.run_step(rcodesign=rc)
        sig = self.signature()
        self.assertNotIn("group.com.example.app", sig)
        self.assertNotIn("com.apple.security.application-groups", sig)
        with open(self.step["xcent"], "rb") as f:
            self.assertEqual(plistlib.load(f), {})

    @unittest.skipUnless(shutil.which("rcodesign"), "rcodesign is not installed")
    def test_row6_removed_setting_strips_entitlements(self):
        rc = shutil.which("rcodesign")
        self.run_step(rcodesign=rc)
        self.assertIn("group.com.example.app", self.signature())
        self.run_step(rcodesign=rc, src="")
        sig = self.signature()
        self.assertNotIn("group.com.example.app", sig)
        self.assertNotIn("ABCDE12345.com.example.app", sig)

    def test_row7_no_rcodesign_no_entitlements_is_quiet(self):
        self.assertEqual(self.run_step(rcodesign="", src=""), "")
        with open(self.exe, "rb") as f:
            self.assertEqual(f.read(), macho())
        self.run_step(rcodesign="")
        err = self.run_step(rcodesign="", src="")
        self.assertIn("may still carry the entitlements of an earlier build", err)
        self.assertIn("com.apple.security.application-groups", err)


PBXPROJ = """// !$*UTF8*$!
{
\tarchiveVersion = 1;
\tobjectVersion = 77;
\tobjects = {
\t\tP0 = {isa = PBXProject; mainGroup = G0; targets = (TA, ); buildConfigurationList = L0; };
\t\tG0 = {isa = PBXGroup; children = (FA, ); sourceTree = "<group>"; };
\t\tFA = {isa = PBXFileReference; path = "App/main.c"; sourceTree = "<group>"; };
\t\tBA = {isa = PBXBuildFile; fileRef = FA; };
\t\tTA = {isa = PBXNativeTarget; name = App; productType = "com.apple.product-type.application"; buildPhases = (A1, A2, ); buildConfigurationList = L1; };
\t\tA1 = {isa = PBXSourcesBuildPhase; files = (BA, ); };
\t\tA2 = {isa = PBXFrameworksBuildPhase; files = (); };
\t\tL0 = {isa = XCConfigurationList; buildConfigurations = (C0, ); defaultConfigurationName = Release; };
\t\tL1 = {isa = XCConfigurationList; buildConfigurations = (C1, ); defaultConfigurationName = Release; };
\t\tC0 = {isa = XCBuildConfiguration; name = Release; buildSettings = {}; };
\t\tC1 = {isa = XCBuildConfiguration; name = Release; buildSettings = {@ENT@PRODUCT_BUNDLE_IDENTIFIER = com.example.app; DEVELOPMENT_TEAM = ABCDE12345; }; };
\t};
\trootObject = P0;
}
"""


ENT_SETTING = 'CODE_SIGN_ENTITLEMENTS = "App/App.entitlements"; '


class Wired(unittest.TestCase):
    def generate(self, sdk, base=None, ent_setting=ENT_SETTING, ents=ENTITLEMENTS, team="ABCDE12345"):
        """ents None: leave App/App.entitlements as it is (absent if it was deleted)."""
        if base is None:
            base = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, base)
        bundle = os.path.join(base, "sdk")
        for plat in ("iPhoneOS", "iPhoneSimulator"):
            os.makedirs(os.path.join(bundle, f"Developer/Platforms/{plat}.platform/Developer/SDKs/{plat}.sdk"),
                        exist_ok=True)
        proj = os.path.join(base, "App.xcodeproj")
        os.makedirs(proj, exist_ok=True)
        with open(os.path.join(proj, "project.pbxproj"), "w") as f:
            f.write(PBXPROJ.replace("@ENT@", ent_setting).replace("DEVELOPMENT_TEAM = ABCDE12345; ",
                                                                  f"DEVELOPMENT_TEAM = {team}; " if team else ""))
        os.makedirs(os.path.join(base, "App"), exist_ok=True)
        with open(os.path.join(base, "App", "main.c"), "w") as f:
            f.write("int main(void) { return 0; }\n")
        if ents is not None:
            with open(os.path.join(base, "App", "App.entitlements"), "wb") as f:
                plistlib.dump(ents, f)
        with mock.patch.dict(os.environ, {"DARWIN_SDK_BUNDLE": bundle}):
            a = xcbuild.parse_args(["-project", proj, "-sdk", sdk, "-configuration", "Release",
                                    "-derivedDataPath", os.path.join(base, "dd")])
            b = xcbuild.Build(a)
            app = b.ws.find("App")
            g = xcbuild.Gen(b, app)
            with open(g.write(b.closure(app))) as f:
                lines = f.read().splitlines()
        steps = os.path.join(g.out, "steps")
        return lines, g, app, sorted(os.listdir(steps)), steps

    def test_row4_device_build_signs(self):
        lines, g, app, steps, d = self.generate("iphoneos")
        ent = [s for s in steps if "-entitlements-" in s]
        self.assertEqual(len(ent), 1, steps)
        with open(os.path.join(d, ent[0])) as f:
            data = json.load(f)
        exe = os.path.join(app.s.get("TARGET_BUILD_DIR"), app.s.get("EXECUTABLE_PATH"))
        self.assertEqual(data["exe"], exe)
        self.assertEqual(data["settings"]["AppIdentifierPrefix"], "ABCDE12345.")
        sign = [l for l in lines if l.startswith("build ") and data["stamp"] in l.split(":")[0]]
        self.assertEqual(len(sign), 1)
        self.assertIn(xcbuild.nesc(exe), sign[0])
        done = [l for l in lines if l.startswith(f"build {xcbuild.nesc(g.done[app])}:")]
        self.assertTrue(done and xcbuild.nesc(data["stamp"]) in done[0], done)

    def test_row4_simulator_build_does_not(self):
        _, _, _, steps, _ = self.generate("iphonesimulator")
        self.assertFalse([s for s in steps if "-entitlements-" in s], steps)

    def sign_statement(self, lines, d, steps):
        ent = [s for s in steps if "-entitlements-" in s]
        self.assertEqual(len(ent), 1, steps)
        path = os.path.join(d, ent[0])
        with open(path) as f:
            data = json.load(f)
        sign = [l for l in lines if l.startswith("build ") and data["stamp"] in l.split(":")[0]]
        self.assertEqual(len(sign), 1)
        return path, data, sign[0]

    def test_row6_step_without_entitlements_setting(self):
        lines, g, app, steps, d = self.generate("iphoneos", ent_setting="")
        _, data, _ = self.sign_statement(lines, d, steps)
        self.assertEqual(data["src"], "")
        done = [l for l in lines if l.startswith(f"build {xcbuild.nesc(g.done[app])}:")]
        self.assertTrue(done and xcbuild.nesc(data["stamp"]) in done[0], done)

    def xcent_through_settings(self, team):
        # a target setting built on the prefix, used by the entitlements: Settings resolves (and caches) it, so the
        # prefix has to be one of its settings, not added to the step's settings afterwards
        ents = {"keychain-access-groups": ["$(KEYCHAIN_GROUP)"],
                "application-identifier": "$(AppIdentifierPrefix)$(PRODUCT_BUNDLE_IDENTIFIER)"}
        setting = ENT_SETTING + 'KEYCHAIN_GROUP = "$(AppIdentifierPrefix)com.example.shared"; '
        lines, _, app, steps, d = self.generate("iphoneos", ent_setting=setting, ents=ents, team=team)
        _, data, _ = self.sign_statement(lines, d, steps)
        exe = data["exe"]
        os.makedirs(os.path.dirname(exe), exist_ok=True)
        with open(exe, "wb") as f:
            f.write(macho())
        with contextlib.redirect_stderr(io.StringIO()):
            xcbuild.sign_entitlements(dict(data, rcodesign=""))
        with open(data["xcent"], "rb") as f:
            return plistlib.load(f), app

    def test_row9_prefix_seeded_before_dependent_settings(self):
        xcent, app = self.xcent_through_settings("ABCDE12345")
        self.assertEqual(xcent, {"keychain-access-groups": ["ABCDE12345.com.example.shared"],
                                 "application-identifier": "ABCDE12345.com.example.app"})
        self.assertEqual(app.s.get("TeamIdentifierPrefix"), "ABCDE12345.")

    def test_row9_no_team_empty_prefix(self):
        xcent, app = self.xcent_through_settings("")
        self.assertEqual(xcent, {"keychain-access-groups": ["com.example.shared"],
                                 "application-identifier": "com.example.app"})
        self.assertNotIn("AppIdentifierPrefix", app.s.keys())

    @unittest.skipUnless(shutil.which("ninja"), "ninja is not installed")
    def test_row8_ninja_reruns_sign_step_when_setting_goes_away(self):
        base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, base)
        mini = os.path.join(base, "mini.ninja")

        def ninja_for(ent_setting):
            lines, _, _, steps, d = self.generate("iphoneos", base=base, ent_setting=ent_setting)
            path, data, stmt = self.sign_statement(lines, d, steps)
            # the statement as generated, up to its implicit inputs (link outputs that this test cannot build); the
            # step file is its explicit input, so ninja reruns the step when, and only when, that file is rewritten
            head = stmt.split(" | ")[0]
            self.assertEqual(head, f"build {xcbuild.nesc(data['stamp'])}: step {xcbuild.nesc(path)}")
            with open(mini, "w") as f:
                f.write(f"rule step\n  command = touch $out\n{head}\n")
            return data

        def ninja():
            r = subprocess.run(["ninja", "-f", mini], cwd=base, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return r.stdout

        self.assertEqual(ninja_for(ENT_SETTING)["src"], os.path.join(base, "App", "App.entitlements"))
        self.assertIn("touch", ninja())
        self.assertIn("no work to do", ninja())
        ninja_for(ENT_SETTING)
        self.assertIn("no work to do", ninja())
        self.assertEqual(ninja_for("")["src"], "")
        self.assertIn("touch", ninja())
        self.assertIn("no work to do", ninja())

    @unittest.skipUnless(shutil.which("ninja"), "ninja is not installed")
    def test_row10_deleted_plist_fails_loudly(self):
        base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, base)
        mini = os.path.join(base, "mini.ninja")
        ent = os.path.join(base, "App", "App.entitlements")

        def ninja_for(ents):
            # the generated step rule (the real sign step) and sign statement, keeping of its implicit inputs only
            # sources (paths no generated statement builds: the link outputs and stamps cannot be built here)
            lines, _, _, steps, d = self.generate("iphoneos", base=base, ents=ents)
            path, data, stmt = self.sign_statement(lines, d, steps)
            built = {o for l in lines if l.startswith("build ")
                     for o in xcbuild.unesc(l[6:].split(": ")[0]).split()}
            head, _, rest = stmt.partition(" | ")
            srcs = [x for x in rest.split(" || ")[0].split() if xcbuild.unesc(x) not in built]
            i = lines.index(stmt)
            rule = [l for l in lines[lines.index("rule step"):][:3] if not l.startswith("  description")]
            with open(mini, "w") as f:
                f.write("\n".join(rule + [head + (" | " + " ".join(srcs) if srcs else ""), lines[i + 1],
                                          lines[i + 2]]) + "\n")
            os.makedirs(os.path.dirname(data["exe"]), exist_ok=True)
            if not os.path.exists(data["exe"]):
                with open(data["exe"], "wb") as f:
                    f.write(macho())
            return data

        def ninja():
            return subprocess.run(["ninja", "-f", mini], cwd=base, capture_output=True, text=True)

        ninja_for(ENTITLEMENTS)
        r = ninja()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no work to do", ninja().stdout)
        os.remove(ent)
        # CODE_SIGN_ENTITLEMENTS unchanged, its file gone: as from a clean build, the sign step must fail on it
        # instead of ninja keeping the earlier .xcent and signature with "no work to do"
        ninja_for(None)
        r = ninja()
        self.assertNotIn("no work to do", r.stdout)
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(ent, r.stdout + r.stderr)
        self.assertIn("CODE_SIGN_ENTITLEMENTS file not found", r.stdout + r.stderr)
        # absent when generated, there when the step runs (made by a Run Script phase, which has no ninja rule for
        # it): the step reads it, so the configured path must not be an input ninja insists on beforehand
        data = ninja_for(None)
        with open(ent, "wb") as f:
            plistlib.dump(ENTITLEMENTS, f)
        r = ninja()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(data["xcent"], "rb") as f:
            self.assertIn("com.apple.security.application-groups", plistlib.load(f))


if __name__ == "__main__":
    unittest.main()
