"""tools/xcbuild.py hands an Icon Composer .icon (Xcode 26+) in a Resources phase to actool with the asset catalogs, as
Xcode does: actool compiles it into Assets.car and writes CFBundleIcons into the partial Info.plist. Copied raw into the
.app (as before), the app has no icon on the home screen.

Rows (expected results written before the code):
  1  icon:  resources() hands an Icon Composer .icon to actool (one call, --app-icon as set), and does not copy it
Mutants (each must fail its row; checked by hand when the test was written):
  M1  drop the .icon branch in resources() -> row 1
"""
import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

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


class IconToActool(unittest.TestCase):
    def test_row1_icon(self):
        with tempfile.TemporaryDirectory() as tmp:
            icon = os.path.join(tmp, "AppIcon.icon")
            make_tree(icon, ["icon.json"])
            dest = os.path.join(tmp, "App.app")
            calls = []

            def run(cmd, **kw):
                calls.append(cmd)
                return types.SimpleNamespace(returncode=0, stdout="", stderr="")

            with mock.patch.object(xcbuild.subprocess, "run", run):
                xcbuild.resources({"dest": dest, "files": [[icon, "folder.iconcomposer.icon", ""]], "platform_dir": tmp,
                                   "sdk": "iphoneos", "min": "17.0", "partial": os.path.join(tmp, "p.plist"),
                                   "appicon": "AppIcon", "family": "1"})
            self.assertFalse(os.path.exists(os.path.join(dest, "AppIcon.icon")))
            self.assertEqual(len(calls), 1)
            self.assertIn(icon, calls[0])
            self.assertEqual(calls[0][calls[0].index("--app-icon") + 1], "AppIcon")


if __name__ == "__main__":
    unittest.main()
