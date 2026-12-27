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
  5  relink:      an extension whose Resources phase (one file) follows its link (Sources, Frameworks, Resources, the
                  usual widget). The Resources stamp and Info.plist wait on the executable only order-only, so
                  5a  the done stamp names the executable as an implicit input
                  5b  with every rule's command replaced by `touch`: build, touch widget.c, build again -> the
                      widget relinks and the app's copy stamp is rebuilt (skipped without ninja)
  6  elsewhere:   the extension sets CONFIGURATION_BUILD_DIR = $(BUILD_DIR)/Elsewhere: the app's copy step copies
                  from the extension's product path there, not from the app's products dir (where step_copy warned
                  "does not exist" and skipped it: a build that succeeded without the extension)
  7  synced:      a synchronized-folder extension that lists only a Frameworks phase (t.phases() appends the
                  synthesized Sources phase after it) compiles its folder's file before it links
  8  vendored:    the app's copy phase embeds a vendored Vendor/Widget.appex while the Widget target makes a
                  Widget.appex: the copy source stays the vendored file and the copy does not wait on the widget's
                  done stamp (8a: sourceTree SOURCE_ROOT, 8b: <group>)
  9  inherited:   a two-target static library: the app's Frameworks and copy phases name libWidget.a through a <group>
                  reference (not Widget's productReference) inside a group whose sourceTree is BUILT_PRODUCTS_DIR, and
                  nothing else ties App to Widget
                  9a  Widget is an implicit dependency of App, its archive rule is emitted and App's link waits on it
                  9b  the copy source is Widget's product path and the copy waits on Widget's done stamp
Mutants (each must fail its row; checked by hand when the test was written):
  M1  walk t.phases() in order -> rows 1 and 7
  M2  drop the product_owner branch of the copy phase -> rows 2, 4, 5b and 6
  M3  done stamp back to `stamp ||` -> rows 3 and 5
  M4  done stamp's implicit inputs back to `prev` alone (no linked product) -> rows 5a and 5b
  M5  copy source left as the phase's path (drop `p = owner.product_path`) -> row 6
  M6  product_target without the provenance check (any file of the product's name) -> rows 8a and 8b
  M7  product_target checks the reference's own sourceTree only (no inherited BUILT_PRODUCTS_DIR) -> rows 9a and 9b
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("xcbuild", TOOLS / "xcbuild.py")
xcbuild = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xcbuild)

# App embeds Widget.appex (Embed Foundation Extensions: dstSubfolderSpec 13). By default Widget lists Frameworks before
# Sources; pbxproj() changes the widget's phases, resources, settings and synchronized folder per fixture.
PBXPROJ = """// !$*UTF8*$!
{
\tarchiveVersion = 1;
\tobjectVersion = 77;
\tobjects = {
\t\tP0 = {isa = PBXProject; mainGroup = G0; targets = (TA, TW, ); buildConfigurationList = L0; };
\t\tG0 = {isa = PBXGroup; children = (FA, FW, FR, PA, PW, FV, @GROUPS@); sourceTree = "<group>"; };
\t\tFA = {isa = PBXFileReference; path = "App/main.c"; sourceTree = "<group>"; };
\t\tFW = {isa = PBXFileReference; path = "Widget/widget.c"; sourceTree = "<group>"; };
\t\tFR = {isa = PBXFileReference; lastKnownFileType = text.json; path = "Widget/data.json"; sourceTree = "<group>"; };
\t\tPA = {isa = PBXFileReference; explicitFileType = wrapper.application; path = App.app; sourceTree = BUILT_PRODUCTS_DIR; };
\t\tPW = {isa = PBXFileReference; explicitFileType = "wrapper.app-extension"; path = Widget.appex; sourceTree = BUILT_PRODUCTS_DIR; };
\t\tFV = {isa = PBXFileReference; explicitFileType = "wrapper.app-extension"; path = "Vendor/Widget.appex"; sourceTree = @VENDOR_TREE@; };
\t\tBA = {isa = PBXBuildFile; fileRef = FA; };
\t\tBW = {isa = PBXBuildFile; fileRef = FW; };
\t\tBR = {isa = PBXBuildFile; fileRef = FR; };
\t\tBE = {isa = PBXBuildFile; fileRef = PW; };
\t\tBV = {isa = PBXBuildFile; fileRef = FV; };
\t\tTA = {isa = PBXNativeTarget; name = App; productType = "com.apple.product-type.application"; productReference = PA; buildPhases = (A1, A2, A3, ); dependencies = (D1, ); buildConfigurationList = L1; };
\t\tA1 = {isa = PBXSourcesBuildPhase; files = (BA, ); };
\t\tA2 = {isa = PBXFrameworksBuildPhase; files = (); };
\t\tA3 = {isa = PBXCopyFilesBuildPhase; dstPath = ""; dstSubfolderSpec = 13; name = "Embed Foundation Extensions"; files = (@EMBED@); };
\t\tD1 = {isa = PBXTargetDependency; target = TW; };
\t\tTW = {isa = PBXNativeTarget; name = Widget; productType = "com.apple.product-type.app-extension"; productReference = PW; buildPhases = (@PHASES@); @SYNCED@buildConfigurationList = L2; };
\t\tW1 = {isa = PBXFrameworksBuildPhase; files = (); };
\t\tW2 = {isa = PBXSourcesBuildPhase; files = (BW, ); };
\t\tW3 = {isa = PBXResourcesBuildPhase; files = (@RESOURCES@); };
\t\tS1 = {isa = PBXFileSystemSynchronizedRootGroup; path = Synced; sourceTree = "<group>"; };
\t\tL0 = {isa = XCConfigurationList; buildConfigurations = (C0, ); defaultConfigurationName = Release; };
\t\tL1 = {isa = XCConfigurationList; buildConfigurations = (C1, ); defaultConfigurationName = Release; };
\t\tL2 = {isa = XCConfigurationList; buildConfigurations = (C2, ); defaultConfigurationName = Release; };
\t\tC0 = {isa = XCBuildConfiguration; name = Release; buildSettings = {}; };
\t\tC1 = {isa = XCBuildConfiguration; name = Release; buildSettings = {PRODUCT_BUNDLE_IDENTIFIER = com.example.app; }; };
\t\tC2 = {isa = XCBuildConfiguration; name = Release; buildSettings = {PRODUCT_BUNDLE_IDENTIFIER = com.example.app.widget; @SETTINGS@}; };
\t};
\trootObject = P0;
}
"""


def pbxproj(phases="W1, W2, W3, ", resources="", settings="", synced=False, embed="BE, ", vendor_tree="SOURCE_ROOT"):
    return (PBXPROJ.replace("@PHASES@", phases).replace("@RESOURCES@", resources).replace("@SETTINGS@", settings)
            .replace("@EMBED@", embed).replace("@VENDOR_TREE@", f'"{vendor_tree}"')
            .replace("@GROUPS@", "S1, " if synced else "")
            .replace("@SYNCED@", "fileSystemSynchronizedGroups = (S1, ); " if synced else ""))


def generate(base, text):
    """build.ninja's path and lines, the Gen, and the App and Widget targets"""
    bundle = os.path.join(base, "sdk")
    os.makedirs(os.path.join(bundle, "Developer/Platforms/iPhoneOS.platform/Developer/SDKs/iPhoneOS.sdk"))
    proj = os.path.join(base, "App.xcodeproj")
    os.makedirs(proj)
    with open(os.path.join(proj, "project.pbxproj"), "w") as f:
        f.write(text)
    for rel, body in (("App/main.c", "int x;\n"), ("Widget/widget.c", "int x;\n"), ("Widget/data.json", "{}\n"),
                      ("Synced/synced.c", "int y;\n")):
        os.makedirs(os.path.dirname(os.path.join(base, rel)), exist_ok=True)
        with open(os.path.join(base, rel), "w") as f:
            f.write(body)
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


class Fixture(unittest.TestCase):
    TEXT = pbxproj()

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = cls.tmp.name
        cls.nf, cls.lines, cls.g, cls.app, cls.widget = generate(cls.base, cls.TEXT)
        cls.exe = os.path.join(cls.widget.s.get("TARGET_BUILD_DIR"), cls.widget.s.get("EXECUTABLE_PATH"))
        cls.appex = getattr(cls.widget, "product_path", "")  # set by Gen for the targets it builds

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def rule(self, out):
        hits = [l for l in self.lines if l.startswith("build ") and out in split(l)[0]]
        self.assertEqual(len(hits), 1, f"one rule for {out}: {hits}")
        return split(hits[0])

    def app_copy(self):
        copy = [l for l in self.lines if l.startswith("build ") and re.search(r"App\.build/xcbuild/copy-\d+\.stamp:", l)]
        self.assertEqual(len(copy), 1, copy)
        return split(copy[0])


class EmbedAppex(Fixture):
    def test_row1_link_after_sources(self):
        _, explicit, _, order = self.rule(self.exe)
        self.assertTrue(any(p.endswith("/widget.o") for p in explicit), f"link inputs: {explicit}")
        self.assertTrue(any(re.search(r"/sources-\d+\.stamp$", p) for p in order), f"link waits on: {order}")

    def test_row2_copy_waits_on_appex_target(self):
        _, explicit, implicit, order = self.app_copy()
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


class RelinkReembeds(Fixture):
    # Sources, Frameworks (the link), then a Resources phase with one file
    TEXT = pbxproj(phases="W2, W1, W3, ", resources="BR, ")

    def test_row5a_done_stamp_names_executable(self):
        _, _, implicit, order = self.rule(self.g.done[self.widget])
        self.assertTrue(any(re.search(r"/resources-\d+\.stamp$", p) for p in implicit), f"fixture shape: {implicit}")
        self.assertIn(self.exe, implicit)
        self.assertEqual(order, [])

    @unittest.skipUnless(shutil.which("ninja"), "ninja is not installed")
    def test_row5b_source_only_relink_reembeds(self):
        # every command only touches its outputs: no compiler, linker or SDK
        touch = 'for f in $out; do mkdir -p "$$(dirname "$$f")"; touch "$$f"; done'
        text = "\n".join(l for l in self.lines if l not in ("  depfile = $out.d", "  deps = gcc"))
        text = re.sub(r"(?m)^  command = .*$", lambda _: "  command = " + touch, text)
        nf = os.path.join(os.path.dirname(self.nf), "touch.ninja")
        with open(nf, "w") as f:
            f.write(text + "\n")
        copy = self.app_copy()[0][0]

        def build():
            r = subprocess.run(["ninja", "-f", nf, self.g.done[self.app]], capture_output=True, text=True,
                               cwd=os.path.dirname(nf))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

        build()
        self.assertTrue(os.path.exists(copy), "first build made the copy stamp")
        before = os.stat(copy).st_mtime_ns
        time.sleep(0.05)
        src = os.path.join(self.base, "Widget", "widget.c")
        later = time.time_ns() + 1_000_000_000
        os.utime(src, ns=(later, later))
        build()
        self.assertGreater(os.stat(self.exe).st_mtime_ns, before, "the widget relinked")
        self.assertGreater(os.stat(copy).st_mtime_ns, before, "the app's copy of the relinked widget re-ran")


class ElsewhereBuildDir(Fixture):
    TEXT = pbxproj(settings='CONFIGURATION_BUILD_DIR = "$(BUILD_DIR)/Elsewhere"; ')

    def test_row6_copy_from_owner_product_path(self):
        self.assertIn("/Elsewhere/", self.appex)
        _, explicit, implicit, _ = self.app_copy()
        with open(explicit[0]) as f:
            data = json.load(f)
        self.assertEqual([src for src, _ in data["copies"]], [self.appex])
        self.assertTrue(data["copies"][0][1].endswith("/App.app/PlugIns/Widget.appex"), data["copies"])
        self.assertIn(self.g.done[self.widget], implicit)


class SyncedFrameworksOnly(Fixture):
    # a synchronized folder, and only a Frameworks phase: t.phases() appends the Sources phase after it
    TEXT = pbxproj(phases="W1, ", synced=True)

    def test_row7_synced_compiles_before_link(self):
        self.assertEqual([ph.get("isa") for ph in self.widget.phases()][:2],
                         ["PBXFrameworksBuildPhase", "PBXSourcesBuildPhase"], "fixture shape")
        _, explicit, _, order = self.rule(self.exe)
        self.assertTrue(any(p.endswith("/synced.o") for p in explicit), f"link inputs: {explicit}")
        self.assertTrue(any(re.search(r"/sources-\d+\.stamp$", p) for p in order), f"link waits on: {order}")


class VendoredCopySource(Fixture):
    # the app embeds a vendored Vendor/Widget.appex (a source file, not a product) while the Widget target makes a
    # Widget.appex of its own: the copy keeps the vendored file and does not wait on the Widget target
    TEXT = pbxproj(embed="BV, ")

    def test_row8a_vendored_copy_source_kept(self):
        vendored = os.path.join(self.base, "Vendor", "Widget.appex")
        _, explicit, implicit, order = self.app_copy()
        with open(explicit[0]) as f:
            data = json.load(f)
        self.assertEqual([src for src, _ in data["copies"]], [vendored])
        self.assertNotIn(self.g.done[self.widget], implicit + order)


class VendoredGroupCopySource(Fixture):
    # the same vendored file, its path relative to its group
    TEXT = pbxproj(embed="BV, ", vendor_tree="<group>")
    test_row8b_vendored_group_copy_source_kept = VendoredCopySource.test_row8a_vendored_copy_source_kept


# App links (and copies) libWidget.a through FL: a <group> reference, not Widget's productReference PL, inside a
# group whose sourceTree is BUILT_PRODUCTS_DIR. No explicit dependency: only the Frameworks phase ties App to Widget.
STATIC_PBXPROJ = """// !$*UTF8*$!
{
\tarchiveVersion = 1;
\tobjectVersion = 77;
\tobjects = {
\t\tP0 = {isa = PBXProject; mainGroup = G0; targets = (TA, TW, ); buildConfigurationList = L0; };
\t\tG0 = {isa = PBXGroup; children = (FA, FW, PA, PL, GP, ); sourceTree = "<group>"; };
\t\tGP = {isa = PBXGroup; name = Built; children = (FL, ); sourceTree = BUILT_PRODUCTS_DIR; };
\t\tFA = {isa = PBXFileReference; path = "App/main.c"; sourceTree = "<group>"; };
\t\tFW = {isa = PBXFileReference; path = "Widget/widget.c"; sourceTree = "<group>"; };
\t\tPA = {isa = PBXFileReference; explicitFileType = wrapper.application; path = App.app; sourceTree = BUILT_PRODUCTS_DIR; };
\t\tPL = {isa = PBXFileReference; explicitFileType = archive.ar; path = libWidget.a; sourceTree = BUILT_PRODUCTS_DIR; };
\t\tFL = {isa = PBXFileReference; lastKnownFileType = archive.ar; path = libWidget.a; sourceTree = "<group>"; };
\t\tBA = {isa = PBXBuildFile; fileRef = FA; };
\t\tBW = {isa = PBXBuildFile; fileRef = FW; };
\t\tBL = {isa = PBXBuildFile; fileRef = FL; };
\t\tBC = {isa = PBXBuildFile; fileRef = FL; };
\t\tTA = {isa = PBXNativeTarget; name = App; productType = "com.apple.product-type.application"; productReference = PA; buildPhases = (A1, A2, A3, ); dependencies = (); buildConfigurationList = L1; };
\t\tA1 = {isa = PBXSourcesBuildPhase; files = (BA, ); };
\t\tA2 = {isa = PBXFrameworksBuildPhase; files = (BL, ); };
\t\tA3 = {isa = PBXCopyFilesBuildPhase; dstPath = lib; dstSubfolderSpec = 7; name = "Copy Library"; files = (BC, ); };
\t\tTW = {isa = PBXNativeTarget; name = Widget; productName = Widget; productType = "com.apple.product-type.library.static"; productReference = PL; buildPhases = (W1, W2, ); dependencies = (); buildConfigurationList = L2; };
\t\tW1 = {isa = PBXSourcesBuildPhase; files = (BW, ); };
\t\tW2 = {isa = PBXFrameworksBuildPhase; files = (); };
\t\tL0 = {isa = XCConfigurationList; buildConfigurations = (C0, ); defaultConfigurationName = Release; };
\t\tL1 = {isa = XCConfigurationList; buildConfigurations = (C1, ); defaultConfigurationName = Release; };
\t\tL2 = {isa = XCConfigurationList; buildConfigurations = (C2, ); defaultConfigurationName = Release; };
\t\tC0 = {isa = XCBuildConfiguration; name = Release; buildSettings = {}; };
\t\tC1 = {isa = XCBuildConfiguration; name = Release; buildSettings = {PRODUCT_BUNDLE_IDENTIFIER = com.example.app; }; };
\t\tC2 = {isa = XCBuildConfiguration; name = Release; buildSettings = {}; };
\t};
\trootObject = P0;
}
"""


class InheritedBuiltProduct(Fixture):
    TEXT = STATIC_PBXPROJ

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lib = cls.exe  # Widget's TARGET_BUILD_DIR/EXECUTABLE_PATH, whether or not Gen built it

    def test_row9a_group_inherited_built_product_links(self):
        self.assertTrue(self.lib.endswith("/libWidget.a"), f"fixture shape: {self.lib}")
        self.assertIn(self.widget, self.app.deps)
        self.assertEqual(getattr(self.widget, "product_path", None), self.lib)
        self.rule(self.lib)  # Widget's archive rule is emitted
        _, _, implicit, _ = self.rule(self.exe_of(self.app))
        self.assertIn(self.lib, implicit)

    def test_row9b_group_inherited_built_product_copies(self):
        _, explicit, implicit, _ = self.app_copy()
        with open(explicit[0]) as f:
            data = json.load(f)
        self.assertEqual([src for src, _ in data["copies"]], [self.lib])
        self.assertIn(self.g.done[self.widget], implicit)

    @staticmethod
    def exe_of(t):
        return os.path.join(t.s.get("TARGET_BUILD_DIR"), t.s.get("EXECUTABLE_PATH"))


if __name__ == "__main__":
    unittest.main()
