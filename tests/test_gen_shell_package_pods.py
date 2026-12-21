"""flutter/tools/gen-shell-package.py: registrant flags for CocoaPods plugins.

A pod plugin gets -fmodule-map-file only when it has Swift sources: CocoaPods
and xcbuild generate <name>.modulemap for a Swift pod, and an Objective-C-only
pod (flutter_local_notifications 18) has none, so naming it is a fatal clang
error ("module map file ... not found").
"""
import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "flutter/tools/gen-shell-package.py"


def pod_plugin(root, name, source):
    ios = root / name / "ios"
    (ios / "Classes").mkdir(parents=True)
    (ios / f"{name}.podspec").write_text(f"Pod::Spec.new {{ |s| s.name = \"{name}\" }}\n")
    (ios / "Classes" / source).write_text("// fixture\n")
    return {"name": name, "path": str(root / name), "native_build": True, "dependencies": []}


class PodModuleMapFlags(unittest.TestCase):
    def flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            app = tmp / "app"
            runner = app / "ios" / "Runner"
            runner.mkdir(parents=True)
            (runner / "AppDelegate.swift").write_text("import Flutter\n")
            (runner / "GeneratedPluginRegistrant.h").write_text("// fixture\n")
            (runner / "GeneratedPluginRegistrant.m").write_text("// fixture\n")
            plugins = [pod_plugin(tmp / "plugins", "swift_pod", "SwiftPodPlugin.swift"),
                       pod_plugin(tmp / "plugins", "objc_pod", "ObjcPodPlugin.m")]
            (app / ".flutter-plugins-dependencies").write_text(json.dumps({"plugins": {"ios": plugins}}))
            out = tmp / "shell"
            subprocess.run(["python3", str(TOOL), str(app), str(out), "15.0"],
                           check=True, capture_output=True, text=True)
            manifest = (out / "Package.swift").read_text()
            m = re.search(r"\.unsafeFlags\((\[.*?\])\)", manifest)
            self.assertIsNotNone(m, manifest)
            return json.loads(m.group(1))

    def test_swift_pod_gets_module_map(self):
        self.assertTrue(any(f.startswith("-fmodule-map-file=") and f.endswith("/swift_pod/swift_pod.modulemap")
                            for f in self.flags()))

    def test_objc_pod_gets_no_module_map(self):
        self.assertFalse(any(f.startswith("-fmodule-map-file=") and "objc_pod" in f for f in self.flags()))

    def test_objc_pod_keeps_header_paths(self):
        flags = self.flags()
        self.assertTrue(any(f.endswith("Pods/Headers/Public/objc_pod") for f in flags))


if __name__ == "__main__":
    unittest.main()
