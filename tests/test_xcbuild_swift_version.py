"""tools/xcbuild.py hands swiftc the -swift-version a target's SWIFT_VERSION asks for. swiftc takes 4, 4.2, 5 and 6;
Xcode passes 4.2 as it is. Cut to 4, a pod that declares swift_version 4.2 (flutter_tts 4.2.5) no longer compiles:
in Swift 4 mode AVAudioSession.Category is a plain NSString and setActive(_:options:) does not exist.

Rows (expected results written before the code):
  1  4.2:      "4.2" -> 4.2, and "4.2.1" -> 4.2 (a patch level still means the 4.2 mode)
  2  majors:   "4", "4.0" -> 4; "5", "5.0" -> 5; "6", "6.0" -> 6
  3  fallback: unset, empty, "3.0" and "garbage" -> 5 (as before)
  4  4.x:      "4.1" -> 4 (no 4.1 mode in swiftc; the nearest older one, as before)
  5  wired:    swift_flags() passes swift_version_flag(SWIFT_VERSION), not the major alone
Mutants (each must fail its row; checked by hand when the test was written):
  M1  the old ver.split(".")[0] -> row 1
  M2  return ver as is -> rows 2 and 3
  M3  call the helper but keep the old expression in swift_flags() -> row 5
"""
import importlib.util
import inspect
import sys
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
spec = importlib.util.spec_from_file_location("xcbuild", TOOLS / "xcbuild.py")
xcbuild = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xcbuild)


class SwiftVersionFlag(unittest.TestCase):
    def check(self, cases):
        for ver, flag in cases:
            with self.subTest(ver=ver):
                self.assertEqual(xcbuild.swift_version_flag(ver), flag)

    def test_row1_4_2_stays(self):
        self.check([("4.2", "4.2"), ("4.2.1", "4.2"), (" 4.2 ", "4.2")])

    def test_row2_majors(self):
        self.check([("4", "4"), ("4.0", "4"), ("5", "5"), ("5.0", "5"), ("6", "6"), ("6.0", "6")])

    def test_row3_fallback(self):
        self.check([(None, "5"), ("", "5"), ("3.0", "5"), ("garbage", "5")])

    def test_row4_other_4x(self):
        self.check([("4.1", "4")])

    def test_row5_wired(self):
        src = inspect.getsource(xcbuild.Build.swift_flags)
        self.assertIn('swift_version_flag(s.get("SWIFT_VERSION"))', src)
        self.assertNotIn('ver.split(".")[0]', src)


if __name__ == "__main__":
    unittest.main()
