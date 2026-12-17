"""linux-bin/xcrun simctl list: x86Sim's phones as CoreSimulator devices (what fastlane scan reads)."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

XCRUN = Path(__file__).resolve().parent.parent / "linux-bin" / "xcrun"

DEVICE_LIST = """\
device-a64-ph1  iPhone 17  1179x2556  iOS  27.2  phone1
device-a64-ph2  iPhone 17 Pro  1179x2556  iOS  27.2  iPhone 17 Pro
"""


class SimctlList(unittest.TestCase):
    def test_lists_every_phone_including_multi_word_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text(f"#!/bin/sh\ncat <<'EOF'\n{DEVICE_LIST}EOF\n")
            x86sim.chmod(0o755)
            out = subprocess.run([str(XCRUN), "simctl", "list", "devices", "-j"], check=True,
                                 capture_output=True, text=True, env={**os.environ, "X86SIM": str(x86sim)}).stdout
        devices = json.loads(out)["devices"]["com.apple.CoreSimulator.SimRuntime.iOS-27-2"]
        self.assertEqual([(d["name"], d["udid"], d["deviceTypeIdentifier"]) for d in devices],
                         [("phone1", "device-a64-ph1", "iPhone 17"),
                          ("iPhone 17 Pro", "device-a64-ph2", "iPhone 17 Pro")])


if __name__ == "__main__":
    unittest.main()


DEVICE_TOUCH_LOG = None


class SimctlDeviceVerbs(unittest.TestCase):
    """install / launch / terminate / io screenshot / listapps route to
    x86sim (what fastlane snapshot and CI drivers call); boot / shutdown
    stay answered as done."""

    def run_simctl(self, *args, x86sim_body="", want_log=True):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text(f"#!/bin/sh\necho x86sim $* >> {log}\n{x86sim_body}")
            x86sim.chmod(0o755)
            r = subprocess.run([str(XCRUN), "simctl", *args], check=True,
                               capture_output=True, text=True,
                               env={**os.environ, "X86SIM": str(x86sim)})
            return r, log.read_text() if want_log else ""

    def test_install_and_launch_and_terminate_route_to_x86sim(self):
        r, log = self.run_simctl("install", "device-a64-ph1", "/stage/App.app")
        self.assertIn("x86sim install device-a64-ph1 /stage/App.app", log)
        r, launch_log = self.run_simctl(
            "launch", "device-a64-ph1", "com.example.app",
            x86sim_body="echo com.example.app: 1234\n")
        self.assertIn("x86sim launch device-a64-ph1 com.example.app", launch_log)
        self.assertEqual(r.stdout.strip(), "com.example.app: 1234")
        r, log = self.run_simctl("terminate", "device-a64-ph1", "com.example.app")
        self.assertIn("x86sim terminate device-a64-ph1 com.example.app", log)

    def test_launch_prints_the_pid_line_x86sim_emits(self):
        r, _ = self.run_simctl("launch", "device-a64-ph1", "com.example.app",
                               x86sim_body="echo com.example.app: 1234\n")
        self.assertEqual(r.stdout.strip(), "com.example.app: 1234")

    def test_io_screenshot_routes_to_x86sim(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "shot.png"
            log = Path(tmp) / "log"
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text(f"#!/bin/sh\necho x86sim $* >> {log}\nprintf 'PNG' > \"$4\"")
            x86sim.chmod(0o755)
            subprocess.run([str(XCRUN), "simctl", "io", "device-a64-ph1",
                            "screenshot", str(png)], check=True,
                           capture_output=True, text=True,
                           env={**os.environ, "X86SIM": str(x86sim)})
            self.assertIn("x86sim io device-a64-ph1 screenshot", log.read_text())
            self.assertEqual(png.read_text(), "PNG")

    def test_listapps_routes_to_x86sim_json(self):
        r, log = self.run_simctl(
            "listapps", "device-a64-ph1",
            x86sim_body='echo \'{"com.example.app":{}}\'\n')
        self.assertIn("x86sim listapps device-a64-ph1", log)
        self.assertIn("com.example", r.stdout)

    def test_boot_and_shutdown_stay_answered_as_done(self):
        r, _ = self.run_simctl("boot", "device-a64-ph1", want_log=False)
        self.assertEqual(r.stdout, "")
        r, _ = self.run_simctl("shutdown", "device-a64-ph1", want_log=False)
        self.assertEqual(r.stdout, "")

    def test_unknown_verb_still_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text("#!/bin/sh\nexit 0")
            x86sim.chmod(0o755)
            r = subprocess.run([str(XCRUN), "simctl", "erase", "device-a64-ph1"],
                               capture_output=True, text=True,
                               env={**os.environ, "X86SIM": str(x86sim)})
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("not routed", r.stderr)
