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
Mutants (each must fail its row; checked by hand when the test was written):
  M1  dump the entitlements without plist_expand -> row 1
  M2  die() when rcodesign is missing -> row 2
  M3  drop --entitlements-xml-file from the rcodesign call -> row 3
  M4  sign every app target (drop the `not b.env` and CODE_SIGNING_ALLOWED checks) -> row 4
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
\t\tC1 = {isa = XCBuildConfiguration; name = Release; buildSettings = {CODE_SIGN_ENTITLEMENTS = "App/App.entitlements"; PRODUCT_BUNDLE_IDENTIFIER = com.example.app; DEVELOPMENT_TEAM = ABCDE12345; }; };
\t};
\trootObject = P0;
}
"""


class Wired(unittest.TestCase):
    def generate(self, sdk):
        base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, base)
        bundle = os.path.join(base, "sdk")
        for plat in ("iPhoneOS", "iPhoneSimulator"):
            os.makedirs(os.path.join(bundle, f"Developer/Platforms/{plat}.platform/Developer/SDKs/{plat}.sdk"))
        proj = os.path.join(base, "App.xcodeproj")
        os.makedirs(proj)
        with open(os.path.join(proj, "project.pbxproj"), "w") as f:
            f.write(PBXPROJ)
        os.makedirs(os.path.join(base, "App"))
        with open(os.path.join(base, "App", "main.c"), "w") as f:
            f.write("int main(void) { return 0; }\n")
        with open(os.path.join(base, "App", "App.entitlements"), "wb") as f:
            plistlib.dump(ENTITLEMENTS, f)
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


if __name__ == "__main__":
    unittest.main()
