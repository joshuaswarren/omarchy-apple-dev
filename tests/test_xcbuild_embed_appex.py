"""tools/xcbuild.py builds an app extension and embeds it in the app, whatever order the extension lists its phases in.

@bacons/apple-targets (Expo widgets) writes the extension's Frameworks phase before its Sources phase. Xcode still
compiles before it links; walking the phases in order linked the .appex with no objects. The app's Embed Foundation
Extensions copy phase then named the .appex bundle directory, which no ninja rule makes:

  ninja: error: '.../Release-iphoneos/Widget.appex', needed by '.../App.build/xcbuild/copy-3.stamp',
  missing and no known rule to make it

The test generates build.ninja for a two-target project (no SDK, compiler or device needed: Gen only writes rules).

Rows (expected results written before the code):
  1  link order:  the extension (Frameworks phase first) links after its Sources phase: its link rule takes the
                  extension's object file, and is the extension's only link rule
  2  embed:       the app's copy stamp has the extension's done stamp as an implicit input and does not name the
                  .appex directory as an input
  3  re-embed:    the extension's done stamp depends on its last steps as implicit inputs (not order-only), so a
                  relinked extension re-runs the copy
  4  ninja:       `ninja -n` accepts the generated file (skipped without ninja)
Mutants (each must fail its row; checked by hand when the test was written):
  M1  walk t.phases() in order -> row 1
  M2  drop the product_owner branch of the copy phase -> rows 2 and 4
  M3  done stamp back to `stamp ||` -> row 3
"""
import importlib.util
import os
import re
import shutil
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

# App embeds Widget.appex (Embed Foundation Extensions: dstSubfolderSpec 13). Widget lists Frameworks before Sources.
PBXPROJ = """// !$*UTF8*$!
{
\tarchiveVersion = 1;
\tobjectVersion = 77;
\tobjects = {
\t\tP0 = {isa = PBXProject; mainGroup = G0; targets = (TA, TW, ); buildConfigurationList = L0; };
\t\tG0 = {isa = PBXGroup; children = (FA, FW, PA, PW, ); sourceTree = "<group>"; };
\t\tFA = {isa = PBXFileReference; path = "App/main.c"; sourceTree = "<group>"; };
\t\tFW = {isa = PBXFileReference; path = "Widget/widget.c"; sourceTree = "<group>"; };
\t\tPA = {isa = PBXFileReference; explicitFileType = wrapper.application; path = App.app; sourceTree = BUILT_PRODUCTS_DIR; };
\t\tPW = {isa = PBXFileReference; explicitFileType = "wrapper.app-extension"; path = Widget.appex; sourceTree = BUILT_PRODUCTS_DIR; };
\t\tBA = {isa = PBXBuildFile; fileRef = FA; };
\t\tBW = {isa = PBXBuildFile; fileRef = FW; };
\t\tBE = {isa = PBXBuildFile; fileRef = PW; };
\t\tTA = {isa = PBXNativeTarget; name = App; productType = "com.apple.product-type.application"; productReference = PA; buildPhases = (A1, A2, A3, ); dependencies = (D1, ); buildConfigurationList = L1; };
\t\tA1 = {isa = PBXSourcesBuildPhase; files = (BA, ); };
\t\tA2 = {isa = PBXFrameworksBuildPhase; files = (); };
\t\tA3 = {isa = PBXCopyFilesBuildPhase; dstPath = ""; dstSubfolderSpec = 13; name = "Embed Foundation Extensions"; files = (BE, ); };
\t\tD1 = {isa = PBXTargetDependency; target = TW; };
\t\tTW = {isa = PBXNativeTarget; name = Widget; productType = "com.apple.product-type.app-extension"; productReference = PW; buildPhases = (W1, W2, W3, ); buildConfigurationList = L2; };
\t\tW1 = {isa = PBXFrameworksBuildPhase; files = (); };
\t\tW2 = {isa = PBXSourcesBuildPhase; files = (BW, ); };
\t\tW3 = {isa = PBXResourcesBuildPhase; files = (); };
\t\tL0 = {isa = XCConfigurationList; buildConfigurations = (C0, ); defaultConfigurationName = Release; };
\t\tL1 = {isa = XCConfigurationList; buildConfigurations = (C1, ); defaultConfigurationName = Release; };
\t\tL2 = {isa = XCConfigurationList; buildConfigurations = (C2, ); defaultConfigurationName = Release; };
\t\tC0 = {isa = XCBuildConfiguration; name = Release; buildSettings = {}; };
\t\tC1 = {isa = XCBuildConfiguration; name = Release; buildSettings = {PRODUCT_BUNDLE_IDENTIFIER = com.example.app; }; };
\t\tC2 = {isa = XCBuildConfiguration; name = Release; buildSettings = {PRODUCT_BUNDLE_IDENTIFIER = com.example.app.widget; }; };
\t};
\trootObject = P0;
}
"""


def generate(base):
    """build.ninja's lines for App, and the App and Widget targets"""
    bundle = os.path.join(base, "sdk")
    os.makedirs(os.path.join(bundle, "Developer/Platforms/iPhoneOS.platform/Developer/SDKs/iPhoneOS.sdk"))
    proj = os.path.join(base, "App.xcodeproj")
    os.makedirs(proj)
    with open(os.path.join(proj, "project.pbxproj"), "w") as f:
        f.write(PBXPROJ)
    for rel in ("App/main.c", "Widget/widget.c"):
        os.makedirs(os.path.dirname(os.path.join(base, rel)), exist_ok=True)
        with open(os.path.join(base, rel), "w") as f:
            f.write("int x;\n")
    with mock.patch.dict(os.environ, {"DARWIN_SDK_BUNDLE": bundle}):
        a = xcbuild.parse_args(["-project", proj, "-sdk", "iphoneos", "-configuration", "Release",
                                "-derivedDataPath", os.path.join(base, "dd")])
        b = xcbuild.Build(a)
        app, widget = b.ws.find("App"), b.ws.find("Widget")
        g = xcbuild.Gen(b, app)
        nf = g.write(b.closure(app))
    with open(nf) as f:
        return nf, f.read().splitlines(), g, app, widget


def split(line):
    """(outputs, explicit inputs, implicit inputs, order-only inputs) of a ninja build line, paths unescaped"""
    m = re.match(r"build ((?:[^:$]|\$.)+?): \S+(.*)", line)
    assert m, line
    outs, rest = m.group(1), m.group(2)
    rest, _, order = rest.partition(" || ")
    explicit, _, implicit = rest.partition(" | ")

    def paths(s):
        return [xcbuild.unesc(p) for p in re.findall(r"(?:[^ $]|\$.)+", s)]

    return paths(outs), paths(explicit), paths(implicit), paths(order)


class EmbedAppex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.nf, cls.lines, cls.g, cls.app, cls.widget = generate(cls.tmp.name)
        cls.exe = os.path.join(cls.widget.s.get("TARGET_BUILD_DIR"), cls.widget.s.get("EXECUTABLE_PATH"))
        cls.appex = cls.widget.product_path

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rule(self, out):
        hits = [l for l in self.lines if l.startswith("build ") and out in split(l)[0]]
        self.assertEqual(len(hits), 1, f"one rule for {out}: {hits}")
        return split(hits[0])

    def test_row1_link_after_sources(self):
        _, explicit, _, order = self.rule(self.exe)
        self.assertTrue(any(p.endswith("/widget.o") for p in explicit), f"link inputs: {explicit}")
        self.assertTrue(any(re.search(r"/sources-\d+\.stamp$", p) for p in order), f"link waits on: {order}")

    def test_row2_copy_waits_on_appex_target(self):
        copy = [l for l in self.lines if l.startswith("build ") and re.search(r"App\.build/xcbuild/copy-\d+\.stamp:", l)]
        self.assertEqual(len(copy), 1, copy)
        _, explicit, implicit, order = split(copy[0])
        self.assertIn(self.g.done[self.widget], implicit)
        self.assertNotIn(self.appex, explicit + implicit + order)

    def test_row3_done_stamp_tracks_last_steps(self):
        _, explicit, implicit, order = self.rule(self.g.done[self.widget])
        self.assertEqual(order, [])
        self.assertTrue(implicit, "the done stamp has implicit inputs")
        self.assertTrue(any(p.endswith("/Info.plist") for p in implicit), implicit)

    @unittest.skipUnless(shutil.which("ninja"), "ninja is not installed")
    def test_row4_ninja_dry_run(self):
        r = subprocess.run(["ninja", "-n", "-f", self.nf, self.g.done[self.app]], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
