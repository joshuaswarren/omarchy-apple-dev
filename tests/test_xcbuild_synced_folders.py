"""tools/xcbuild.py builds the files of Xcode 16 synchronized folders (PBXFileSystemSynchronizedRootGroup), as Xcode
does: every file under the folder belongs to each target that lists the folder in fileSystemSynchronizedGroups, minus
the membershipExceptions of that target's PBXFileSystemSynchronizedBuildFileExceptionSet. @bacons/apple-targets (Expo
widgets) makes its extension targets this way, with empty Sources and Resources phases.

Rows (expected results written before the code):
  1  classify:   .swift/.m -> sources, .h -> headers, .xcassets / .icon (one item, not walked) and other files ->
                 resources, X.lproj/* -> resources localized to X, .entitlements / .xcconfig -> nothing
  2  exceptions: a file or a whole folder in membershipExceptions is left out; the target's INFOPLIST_FILE and
                 CODE_SIGN_ENTITLEMENTS are left out even when not listed
  3  project:    Build.sync_files reads the folder of a pbxproj target (path relative to its parent group), honours
                 only the exception sets whose target is this one, and phase_files appends the folder's sources to
                 the Sources phase and its resources to the Resources phase
  4  folders:    a folder in explicitFolders is one resource, not walked; Build.sync_files reads explicitFolders
                 from the pbxproj, and resources() copies it whole (Payload/config.json under Payload/ in the bundle,
                 no config.json at the bundle root)
  5  types:      explicitFileTypes pick the compiler, not just the phase: Gen.target hands Generated.src (typed
                 sourcecode.swift) to swiftc, and compiles Bridge.cpp (typed sourcecode.cpp.objcpp) with
                 -x objective-c++; untyped Plain.cpp stays C++. Running the swiftc step (run_step, stub swiftc)
                 puts Generated.src in the response file as a *.swift link to it, Lib.swift as it is
  6  swiftc:     swift_named passes a Swift-typed file under another suffix to swiftc as a NAME.swift symlink to it
                 (swiftc refuses other suffixes: "unexpected input file"); *.swift files pass through untouched; a
                 link never takes the basename of a *.swift in the list, even one later in it (extensionless Helper
                 next to Sub/Helper.swift: swiftc refuses 'filename "Helper.swift" used twice')
  7  inputs:     a folder resource (explicitFolders Payload) is a ninja input with its subfolders and files: on a real
                 ninja edge, editing Payload/config.json runs the step again, and so does adding Payload/sub/new.json
                 (the folder's mtime), and so does editing hidden Payload/.settings.json or a file under
                 Payload/.well-known (copytree copies them; their folder's mtime does not change); the inputs under
                 Payload are exactly what resources() copies; nothing changed, nothing runs. Skipped without ninja
Mutants (each must fail its row; checked by hand when the test was written):
  M1  walk into .xcassets -> row 1
  M2  ignore exception sets -> row 2
  M3  take exception sets of every target -> row 3
  M4  drop the explicit_folders branch in sync_folder_files (walk the folder) -> row 4
  M5  Build.sync_files does not pass explicitFolders -> row 4
  M6  source_lang ignores explicitFileType (suffix only, as before) -> row 5
  M7  Gen.target picks Swift files by p.endswith(".swift") again -> row 5
  M8  swift_named returns FILES unchanged -> row 6
  M9  swift_named starts with no reserved names (used = set()) -> row 6
  M10 run_step passes d["files"] to swiftc without swift_named -> row 5
  M11 Resources inputs are only the phase's files (os.path.isfile, as before) -> row 7
  M12 resource_inputs leaves out subfolders -> row 7
  M13 resource_inputs leaves out the folder itself -> row 7
  M14 resource_inputs skips dot entries again (not x.startswith(".")) -> row 7
"""
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("xcbuild", TOOLS / "xcbuild.py")
xcbuild = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xcbuild)


def make_tree(root, files):
    for rel in files:
        p = os.path.join(root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write("x")


WIDGET_FILES = [
    "Widget.swift", "Helpers/Snapshot.swift", "Bridge.m", "Bridge.h", "Info.plist", "expo-target.config.js",
    "Assets.xcassets/Contents.json", "Assets.xcassets/a.imageset/Contents.json", "App.icon/icon.json",
    "en.lproj/Localizable.strings", "data.json", "generated.entitlements", "Base.xcconfig",
    "Preview Content/Preview.swift",
]

PBXPROJ = """// !$*UTF8*$!
{
	archiveVersion = 1;
	objectVersion = 77;
	objects = {
		P0 = {isa = PBXProject; mainGroup = G0; targets = (T1, T2, ); buildConfigurationList = L0; };
		G0 = {isa = PBXGroup; children = (G1, ); sourceTree = "<group>"; };
		G1 = {isa = PBXGroup; children = (S1, ); name = "expo:targets"; path = ../targets; sourceTree = "<group>"; };
		S1 = {isa = PBXFileSystemSynchronizedRootGroup; path = widget; exceptions = (E1, E2, ); explicitFileTypes = {}; explicitFolders = (); sourceTree = "<group>"; };
		E1 = {isa = PBXFileSystemSynchronizedBuildFileExceptionSet; target = T1; membershipExceptions = ("expo-target.config.js", "Preview Content", ); };
		E2 = {isa = PBXFileSystemSynchronizedBuildFileExceptionSet; target = T2; membershipExceptions = ("Widget.swift", ); };
		T1 = {isa = PBXNativeTarget; name = Widget; productType = "com.apple.product-type.app-extension"; buildPhases = (B1, B2, ); fileSystemSynchronizedGroups = (S1, ); buildConfigurationList = L0; };
		T2 = {isa = PBXNativeTarget; name = Other; productType = "com.apple.product-type.app-extension"; buildPhases = (); fileSystemSynchronizedGroups = (S1, ); buildConfigurationList = L0; };
		B1 = {isa = PBXSourcesBuildPhase; files = (); };
		B2 = {isa = PBXResourcesBuildPhase; files = (); };
		L0 = {isa = XCConfigurationList; buildConfigurations = (C0, ); defaultConfigurationName = Release; };
		C0 = {isa = XCBuildConfiguration; name = Release; buildSettings = {}; };
	};
	rootObject = P0;
}
"""


def rels(items, root):
    return sorted(os.path.relpath(p, root) for p, _, _, _ in items)


class SyncFolderFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "widget")
        make_tree(self.root, WIDGET_FILES)

    def tearDown(self):
        self.tmp.cleanup()

    def test_row1_classify(self):
        got = xcbuild.sync_folder_files(self.root)
        self.assertEqual(rels(got["sources"], self.root),
                         ["Bridge.m", "Helpers/Snapshot.swift", "Preview Content/Preview.swift", "Widget.swift"])
        self.assertEqual(rels(got["headers"], self.root), ["Bridge.h"])
        self.assertEqual(rels(got["resources"], self.root),
                         ["App.icon", "Assets.xcassets", "Info.plist", "data.json", "en.lproj/Localizable.strings",
                          "expo-target.config.js"])
        lproj = {os.path.relpath(p, self.root): lp for p, _, _, lp in got["resources"]}
        self.assertEqual(lproj["en.lproj/Localizable.strings"], "en")
        self.assertEqual(lproj["data.json"], "")

    def test_row2_exceptions(self):
        got = xcbuild.sync_folder_files(self.root, ["expo-target.config.js", "Preview Content/"],
                                        skip=[os.path.join(self.root, "Info.plist")])
        self.assertEqual(rels(got["sources"], self.root), ["Bridge.m", "Helpers/Snapshot.swift", "Widget.swift"])
        self.assertNotIn("Info.plist", rels(got["resources"], self.root))
        self.assertNotIn("expo-target.config.js", rels(got["resources"], self.root))


class ProjectSyncFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.tmp.name
        make_tree(os.path.join(base, "targets", "widget"), WIDGET_FILES)
        self.ios = os.path.join(base, "ios")
        os.makedirs(os.path.join(self.ios, "App.xcodeproj"))
        with open(os.path.join(self.ios, "App.xcodeproj", "project.pbxproj"), "w") as f:
            f.write(PBXPROJ)
        self.widget = os.path.join(base, "targets", "widget")

    def tearDown(self):
        self.tmp.cleanup()

    def test_row3_project(self):
        proj = xcbuild.Project(os.path.join(self.ios, "App.xcodeproj"))
        t1, t2 = proj.targets
        t1.s = xcbuild.Settings([{"SRCROOT": self.ios, "INFOPLIST_FILE": "../targets/widget/Info.plist",
                                  "CODE_SIGN_ENTITLEMENTS": "../targets/widget/generated.entitlements"}])
        t2.s = xcbuild.Settings([{"SRCROOT": self.ios}])
        b = types.SimpleNamespace(sdkroot=None)
        b.sync_files = types.MethodType(xcbuild.Build.sync_files, b)
        b.phase_files = types.MethodType(xcbuild.Build.phase_files, b)
        src = b.phase_files(t1, proj.o["B1"])
        self.assertEqual(rels([x for x in src if x[0].endswith((".swift", ".m"))], self.widget),
                         ["Bridge.m", "Helpers/Snapshot.swift", "Widget.swift"])
        res = rels(b.phase_files(t1, proj.o["B2"]), self.widget)
        self.assertEqual(res, ["App.icon", "Assets.xcassets", "data.json", "en.lproj/Localizable.strings"])
        # T2's exception set drops Widget.swift and keeps the rest; T1's exceptions do not apply to it
        other = rels(b.sync_files(t2)["sources"], self.widget)
        self.assertNotIn("Widget.swift", other)
        self.assertIn("Preview Content/Preview.swift", other)
        # a target with no phases still builds its folder (synthesized Sources and Resources phases)
        self.assertEqual({ph["isa"] for ph in t2.phases()}, {"PBXSourcesBuildPhase", "PBXResourcesBuildPhase"})


TYPED_PBXPROJ = """// !$*UTF8*$!
{
\tarchiveVersion = 1;
\tobjectVersion = 77;
\tobjects = {
\t\tP0 = {isa = PBXProject; mainGroup = G0; targets = (T1, ); buildConfigurationList = L0; };
\t\tG0 = {isa = PBXGroup; children = (S1, ); sourceTree = "<group>"; };
\t\tS1 = {isa = PBXFileSystemSynchronizedRootGroup; path = Lib; explicitFileTypes = {Generated.src = sourcecode.swift; Bridge.cpp = sourcecode.cpp.objcpp; }; explicitFolders = (Payload, ); sourceTree = "<group>"; };
\t\tT1 = {isa = PBXNativeTarget; name = Lib; productType = "com.apple.product-type.library.static"; buildPhases = (); fileSystemSynchronizedGroups = (S1, ); buildConfigurationList = L0; };
\t\tL0 = {isa = XCConfigurationList; buildConfigurations = (C0, ); defaultConfigurationName = Release; };
\t\tC0 = {isa = XCBuildConfiguration; name = Release; buildSettings = {}; };
\t};
\trootObject = P0;
}
"""
TYPED_FILES = ["Lib.swift", "Generated.src", "Bridge.cpp", "Plain.cpp", "Payload/config.json", "Payload/sub/more.json",
               "data.json"]


class ExplicitFoldersAndTypes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ios = self.tmp.name
        self.lib = os.path.join(self.ios, "Lib")
        make_tree(self.lib, TYPED_FILES)
        os.makedirs(os.path.join(self.ios, "App.xcodeproj"))
        with open(os.path.join(self.ios, "App.xcodeproj", "project.pbxproj"), "w") as f:
            f.write(TYPED_PBXPROJ)
        self.proj = xcbuild.Project(os.path.join(self.ios, "App.xcodeproj"))
        self.t = self.proj.targets[0]
        dd = os.path.join(self.ios, "dd")
        tmp = os.path.join(dd, "Lib.build")
        self.t.s = xcbuild.Settings([{
            "SRCROOT": self.ios, "TARGET_TEMP_DIR": tmp, "BUILT_PRODUCTS_DIR": os.path.join(dd, "Products"),
            "CONFIGURATION_BUILD_DIR": os.path.join(dd, "Products"), "TARGET_BUILD_DIR": os.path.join(dd, "Products"),
            "DERIVED_FILE_DIR": tmp + "/DerivedSources", "DERIVED_SOURCES_DIR": tmp + "/DerivedSources",
            "OBJECT_FILE_DIR_normal": tmp + "/Objects-normal", "SWIFT_MODULE_NAME": "Lib",
            "SWIFT_OBJC_INTERFACE_HEADER_NAME": "Lib-Swift.h", "EXECUTABLE_PATH": "libLib.a"}])
        self.t.deps = []
        b = types.SimpleNamespace(sdkroot=None, dd=dd, arch="arm64", os="ios", env="simulator", swiftc="swiftc",
                                  sdk="iphonesimulator", platform_dir=self.ios, dt_key="IPHONEOS_DEPLOYMENT_TARGET")
        b.sync_files = types.MethodType(xcbuild.Build.sync_files, b)
        b.phase_files = types.MethodType(xcbuild.Build.phase_files, b)
        b.swift_flags = lambda t, hm, mm: []
        b.clang_flags = lambda t, lang, hm: ["-x", lang]
        self.b = b

    def tearDown(self):
        self.tmp.cleanup()

    def test_row4_explicit_folders(self):
        got = xcbuild.sync_folder_files(self.lib, explicit_folders=["Payload"])
        self.assertEqual(rels(got["resources"], self.lib), ["Generated.src", "Payload", "data.json"])
        # read from the pbxproj, and copied whole into the bundle
        res = self.b.sync_files(self.t)["resources"]
        self.assertEqual(rels(res, self.lib), ["Payload", "data.json"])
        dest = os.path.join(self.ios, "Lib.bundle")
        xcbuild.resources({"dest": dest, "platform_dir": self.ios, "sdk": "iphonesimulator", "min": "17.0",
                           "files": [(p, "", lp) for p, _, _, lp in res]})
        self.assertTrue(os.path.isfile(os.path.join(dest, "Payload", "config.json")))
        self.assertTrue(os.path.isfile(os.path.join(dest, "Payload", "sub", "more.json")))
        self.assertFalse(os.path.exists(os.path.join(dest, "config.json")))
        self.assertFalse(os.path.exists(os.path.join(dest, "more.json")))

    def test_row5_explicit_types_pick_the_compiler(self):
        # a stub swiftc that keeps the response file run_step hands it
        stub = os.path.join(self.ios, "swiftc-stub")
        with open(stub, "w") as f:
            f.write('#!/bin/sh\ncp "${1#@}" "$0.rsp"\n')
        os.chmod(stub, 0o755)
        self.b.swiftc = stub
        g = xcbuild.Gen(self.b, self.ios)
        g.hmaps = lambda t: []
        g.target(self.t)
        steps = os.path.join(self.b.dd, "xcbuild", "steps")
        names = [n for n in sorted(os.listdir(steps)) if "-swiftc-" in n]
        swiftc = [json.loads(Path(steps, n).read_text()) for n in names]
        self.assertEqual(len(swiftc), 1)
        self.assertEqual(sorted(os.path.relpath(p, self.lib) for p in swiftc[0]["files"]), ["Generated.src", "Lib.swift"])
        # run the step: swiftc gets Generated.src as a *.swift path (a link to it), Lib.swift as it is
        xcbuild.run_step(os.path.join(steps, names[0]))
        args = shlex.split(Path(stub + ".rsp").read_text())
        inputs = {os.path.realpath(a): a for a in args if os.path.realpath(a).startswith(os.path.realpath(self.lib))}
        self.assertEqual(sorted(os.path.basename(p) for p in inputs), ["Generated.src", "Lib.swift"])
        self.assertTrue(inputs[os.path.realpath(os.path.join(self.lib, "Generated.src"))].endswith(".swift"))
        self.assertEqual(inputs[os.path.realpath(os.path.join(self.lib, "Lib.swift"))], os.path.join(self.lib, "Lib.swift"))
        flags = {}
        for i, line in enumerate(g.lines):
            if line.startswith("build ") and ": cc " in line:
                flags[os.path.basename(line.split(": cc ", 1)[1].split(" ||")[0])] = g.lines[i + 1]
        self.assertEqual(sorted(flags), ["Bridge.cpp", "Plain.cpp"])
        self.assertIn("-x objective-c++", flags["Bridge.cpp"])
        self.assertIn("-x c++", flags["Plain.cpp"])

    def test_row6_swift_named(self):
        links = os.path.join(self.ios, "links")
        got = xcbuild.swift_named([os.path.join(self.lib, "Lib.swift"), os.path.join(self.lib, "Generated.src")], links)
        self.assertEqual(got[0], os.path.join(self.lib, "Lib.swift"))
        self.assertTrue(got[1].endswith(".swift"))
        self.assertEqual(os.path.realpath(got[1]), os.path.realpath(os.path.join(self.lib, "Generated.src")))
        # a second run (an incremental build) replaces the link
        self.assertEqual(xcbuild.swift_named([os.path.join(self.lib, "Generated.src")], links), got[1:])
        # an extensionless Swift-typed Helper next to a Helper.swift, which comes later in the list: the link takes
        # another name, so no two inputs share a basename (swiftc: filename "Helper.swift" used twice)
        make_tree(self.lib, ["Helper", "Sub/Helper.swift"])
        files = [os.path.join(self.lib, "Helper"), os.path.join(self.lib, "Sub", "Helper.swift"),
                 os.path.join(self.lib, "Lib.swift"), os.path.join(self.lib, "Generated.src")]
        got = xcbuild.swift_named(files, links)
        self.assertEqual(got[1:3], files[1:3])
        self.assertTrue(got[0].endswith(".swift") and got[3].endswith(".swift"))
        self.assertEqual(os.path.realpath(got[0]), os.path.realpath(files[0]))
        base = [os.path.basename(p) for p in got]
        self.assertEqual(len(set(base)), len(base), base)

    def test_row7_folder_resource_inputs(self):
        # hidden payload that resources() copies too (copytree takes every entry)
        make_tree(self.lib, ["Payload/.settings.json", "Payload/.well-known/apple-app-site-association"])
        g = xcbuild.Gen(self.b, self.ios)
        g.hmaps = lambda t: []
        g.target(self.t)
        line = next(x for x in g.lines if x.startswith("build ") and "resources-" in x.split(":")[0])
        ins = line.split(" | ", 1)[1].split(" || ")[0]
        for rel in ("Payload", "Payload/sub", "Payload/config.json", "Payload/sub/more.json", "data.json",
                    "Payload/.settings.json", "Payload/.well-known", "Payload/.well-known/apple-app-site-association"):
            self.assertIn(xcbuild.nesc(os.path.join(self.lib, rel)), ins.split(" "))
        # the inputs under Payload are exactly what resources() copies into the bundle
        dest = os.path.join(self.ios, "Lib.bundle")
        xcbuild.resources({"dest": dest, "platform_dir": self.ios, "sdk": "iphonesimulator", "min": "17.0",
                           "files": [(os.path.join(self.lib, "Payload"), "", "")]})
        copied = sorted(os.path.relpath(os.path.join(d, x), dest) for d, ds, ns in os.walk(dest) for x in ds + ns)
        tracked = sorted(os.path.relpath(xcbuild.unesc(x), self.lib) for x in ins.split(" ")
                         if xcbuild.unesc(x).startswith(os.path.join(self.lib, "Payload")))
        self.assertEqual(tracked, copied)
        ninja = shutil.which("ninja")
        if not ninja:
            self.skipTest("ninja not installed")
        # the same inputs on a real ninja edge: editing a file inside Payload, or adding one, runs it again. Times are
        # set by hand (inputs in the past, the stamp after them) so the test does not hang on mtime granularity.
        work = os.path.join(self.ios, "nj")
        os.makedirs(work)
        Path(work, "build.ninja").write_text(
            "rule rec\n  command = echo run >> log && touch $out\n" f"build stamp: rec | {ins}\n")
        clock = [time.time() - 10000]

        def tick(p):
            clock[0] += 10
            os.utime(p, (clock[0], clock[0]))

        for d, dirs, names in os.walk(self.lib):
            for x in dirs + names:
                os.utime(os.path.join(d, x), (clock[0], clock[0]))

        def runs():
            subprocess.run([ninja, "-C", work], check=True, capture_output=True)
            tick(os.path.join(work, "stamp"))
            return len(Path(work, "log").read_text().splitlines())

        self.assertEqual([runs(), runs()], [1, 1])
        tick(os.path.join(self.lib, "Payload", "config.json"))
        self.assertEqual([runs(), runs()], [2, 2])
        Path(self.lib, "Payload", "sub", "new.json").write_text("{}")
        tick(os.path.join(self.lib, "Payload", "sub", "new.json"))
        tick(os.path.join(self.lib, "Payload", "sub"))
        self.assertEqual([runs(), runs()], [3, 3])
        # editing a hidden file runs it again (its folder's mtime does not change), at the top and in a dot folder
        tick(os.path.join(self.lib, "Payload", ".settings.json"))
        self.assertEqual([runs(), runs()], [4, 4])
        tick(os.path.join(self.lib, "Payload", ".well-known", "apple-app-site-association"))
        self.assertEqual([runs(), runs()], [5, 5])


if __name__ == "__main__":
    unittest.main()
