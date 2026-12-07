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
