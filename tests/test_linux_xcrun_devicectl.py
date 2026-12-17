"""linux-bin/xcrun devicectl: Xcode's physical-device CLI, routed to pymobiledevice3 (the tool device-run.sh drives)."""

import json
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

XCRUN = Path(__file__).resolve().parent.parent / "linux-bin" / "xcrun"

# `pymobiledevice3 usbmux list`: one lockdown short_info per device, ConnectionType from usbmuxd.
USBMUX_LIST = [
    {"Identifier": "00008140-0011223344556677", "DeviceClass": "iPhone", "DeviceName": "Josh's iPhone",
     "BuildVersion": "23C55", "ProductVersion": "27.2", "ProductType": "iPhone18,1",
     "UniqueDeviceID": "00008140-0011223344556677", "ConnectionType": "USB"},
    {"Identifier": "00008112-8899AABBCCDDEEFF", "DeviceClass": "iPad", "DeviceName": "Studio iPad",
     "BuildVersion": "23C55", "ProductVersion": "27.2", "ProductType": "iPad16,3",
     "UniqueDeviceID": "00008112-8899AABBCCDDEEFF", "ConnectionType": "Network"},
]

# `pymobiledevice3 apps list`: installation_proxy's records, keyed by bundle id.
APPS_LIST = {
    "com.example.app": {"CFBundleIdentifier": "com.example.app", "CFBundleDisplayName": "Example",
                        "CFBundleShortVersionString": "1.2", "CFBundleVersion": "42",
                        "Path": "/private/var/containers/Bundle/Application/X/Example.app"},
}

UDID = "00008140-0011223344556677"

# A stand-in pymobiledevice3: logs its argv, answers usbmux list / apps list / dvt launch, fails on FAKE_PMD3_FAIL.
FAKE = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_PMD3_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if os.environ.get("FAKE_PMD3_FAIL"):
    sys.stderr.write("WARNING: usbmuxd handshake retried\\nWARNING: pairing record reloaded\\n"
                     "ERROR: Device is not connected\\n")
    sys.exit(1)
if os.environ.get("FAKE_PMD3_SILENT_FAIL"):
    sys.exit(3)
a = sys.argv[1:]
if a[:2] == ["usbmux", "list"]:
    print(os.environ["FAKE_USBMUX"])
elif a[:2] == ["apps", "list"]:
    print(os.environ["FAKE_APPS"])
elif a[:3] == ["developer", "dvt", "launch"]:
    print("Process launched with pid 4321")
elif a[:3] == ["developer", "dvt", "proclist"]:
    print(os.environ["FAKE_PROCS"])
"""

# `pymobiledevice3 developer dvt proclist`: the instrumented runningProcesses records.
PROCS_LIST = [
    {"pid": 4321, "name": "Example", "realAppName": "Example", "bundleIdentifier": "com.example.app",
     "isApplication": True, "startDate": "2026-12-17 19:50:00 +0000"},
    {"pid": 42, "name": "SpringBoard", "isApplication": False},
]


class Devicectl(unittest.TestCase):
    def run_devicectl(self, *args, fail=False, silent_fail=False, json_output=True):
        with tempfile.TemporaryDirectory() as tmp:
            pmd3 = Path(tmp) / "pymobiledevice3"
            pmd3.write_text(FAKE)
            pmd3.chmod(0o755)
            log = Path(tmp) / "log"
            out = Path(tmp) / "out.json"
            env = {**os.environ, "PYMOBILEDEVICE3": str(pmd3), "FAKE_PMD3_LOG": str(log),
                   "FAKE_USBMUX": json.dumps(USBMUX_LIST), "FAKE_APPS": json.dumps(APPS_LIST),
                   "FAKE_PROCS": json.dumps(PROCS_LIST)}
            if fail:
                env["FAKE_PMD3_FAIL"] = "1"
            if silent_fail:
                env["FAKE_PMD3_SILENT_FAIL"] = "1"
            # The verb, then --json-output: after a launch's app it would be the app's own argument.
            n = 2 if args[:1] == ("list",) else 3
            args = [a.replace("{out}", str(out)) for a in args]
            argv = [str(XCRUN), "devicectl", *args[:n], *(["--json-output", str(out)] if json_output else []),
                    *args[n:]]
            r = subprocess.run(argv, capture_output=True, text=True, env=env)
            calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            doc = json.loads(out.read_text()) if out.exists() else None
            return r, calls, doc

    def test_list_devices_reads_usbmux_and_writes_devicectl_json(self):
        r, calls, doc = self.run_devicectl("list", "devices")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["usbmux", "list"]])
        self.assertEqual(doc["info"]["outcome"], "success")
        devices = doc["result"]["devices"]
        self.assertEqual([(d["identifier"], d["hardwareProperties"]["udid"], d["deviceProperties"]["name"],
                           d["deviceProperties"]["osVersionNumber"], d["hardwareProperties"]["productType"],
                           d["hardwareProperties"]["platform"], d["connectionProperties"]["transportType"])
                          for d in devices],
                         [(UDID, UDID, "Josh's iPhone", "27.2", "iPhone18,1", "iOS", "wired"),
                          ("00008112-8899AABBCCDDEEFF", "00008112-8899AABBCCDDEEFF", "Studio iPad", "27.2",
                           "iPad16,3", "iOS", "localNetwork")])
        self.assertIn("Josh's iPhone", r.stdout)
        self.assertIn(UDID, r.stdout)

    def test_install_app_routes_to_apps_install_on_the_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp) / "Example.app"
            app.mkdir()
            with open(app / "Info.plist", "wb") as f:
                plistlib.dump({"CFBundleIdentifier": "com.example.app"}, f)
            r, calls, doc = self.run_devicectl("device", "install", "app", "--device", UDID, str(app))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["apps", "install", str(app), "--udid", UDID]])
        self.assertEqual(doc["result"]["installedApplications"][0]["bundleID"], "com.example.app")

    def test_uninstall_app_routes_to_apps_uninstall(self):
        r, calls, _ = self.run_devicectl("device", "uninstall", "app", "--device", UDID, "com.example.app")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["apps", "uninstall", "com.example.app", "--udid", UDID]])

    def test_launch_keeps_a_running_instance_unless_asked_and_reports_the_pid(self):
        r, calls, doc = self.run_devicectl("device", "process", "launch", "--device", UDID,
                                           "com.example.app", "--flag", "value")
        self.assertEqual(r.returncode, 0, r.stderr)
        # devicectl only terminates a running instance on --terminate-existing; dvt launch kills by default.
        self.assertEqual(calls, [["developer", "dvt", "launch", "com.example.app --flag value",
                                  "--udid", UDID, "--no-kill-existing"]])
        self.assertEqual(doc["result"]["process"]["processIdentifier"], 4321)
        self.assertIn("Launched application with com.example.app bundle identifier.", r.stdout)

    def test_launch_passes_the_apps_own_arguments_through_untouched(self):
        # devicectl's own -v/-q/-j/--timeout after the app belong to the app, as on macOS.
        r, calls, doc = self.run_devicectl("device", "process", "launch", "--device", UDID, "com.example.app",
                                           "-v", "--flag", "-j", "x", "--quiet", "--timeout", "5")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "dvt", "launch", "com.example.app -v --flag -j x --quiet --timeout 5",
                                  "--udid", UDID, "--no-kill-existing"]])
        self.assertEqual(doc["info"]["outcome"], "success")

    def test_options_take_the_equals_form(self):
        r, calls, doc = self.run_devicectl("device", "uninstall", "app", f"--device={UDID}",
                                           "--json-output={out}", "com.example.app", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["apps", "uninstall", "com.example.app", "--udid", UDID]])
        self.assertEqual(doc["info"]["outcome"], "success")

    def test_options_after_the_app_still_count_outside_launch(self):
        r, calls, doc = self.run_devicectl("device", "uninstall", "app", "com.example.app", "--device", UDID,
                                           "-j", "{out}", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["apps", "uninstall", "com.example.app", "--udid", UDID]])
        self.assertEqual(doc["info"]["outcome"], "success")

    def test_launch_options_map_to_dvt_launch_options(self):
        _, calls, _ = self.run_devicectl("device", "process", "launch", "--device", UDID,
                                         "--terminate-existing", "--start-stopped",
                                         "--environment-variables", '{"OS_ACTIVITY_DT_MODE": "YES"}',
                                         "com.example.app")
        self.assertEqual(calls, [["developer", "dvt", "launch", "com.example.app", "--udid", UDID,
                                  "--kill-existing", "--suspended", "--env", "OS_ACTIVITY_DT_MODE=YES"]])

    def test_info_apps_lists_installed_apps_in_devicectl_shape(self):
        r, calls, doc = self.run_devicectl("device", "info", "apps", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["apps", "list", "--udid", UDID]])
        self.assertEqual(doc["result"]["apps"], [{
            "bundleIdentifier": "com.example.app", "name": "Example", "version": "1.2", "bundleVersion": "42",
            "url": "file:///private/var/containers/Bundle/Application/X/Example.app/"}])
        self.assertIn("Example  com.example.app  1.2", r.stdout)

    def test_a_failing_device_call_fails_devicectl_with_its_error(self):
        r, _, doc = self.run_devicectl("device", "uninstall", "app", "--device", UDID, "com.example.app", fail=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(doc["info"]["outcome"], "failed")
        # pymobiledevice3's last line is the error; earlier lines are its warnings.
        self.assertEqual(doc["error"]["userInfo"]["NSLocalizedDescription"]["string"], "ERROR: Device is not connected")

    def test_a_silent_failure_still_names_the_call(self):
        r, _, doc = self.run_devicectl("device", "uninstall", "app", "--device", UDID, "com.example.app",
                                       silent_fail=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(doc["error"]["userInfo"]["NSLocalizedDescription"]["string"], "pymobiledevice3 apps exited 3")

    def test_device_verbs_need_the_device_like_devicectl(self):
        r, calls, _ = self.run_devicectl("device", "uninstall", "app", "com.example.app")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--device", r.stderr)

    def test_unrouted_verbs_say_so(self):
        r, calls, _ = self.run_devicectl("device", "copy", "to", "--device", UDID, json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("not routed on Linux", r.stderr)

    def test_without_pymobiledevice3_it_says_what_it_needs(self):
        env = {k: v for k, v in os.environ.items() if k != "PYMOBILEDEVICE3"}
        with tempfile.TemporaryDirectory() as home:
            env.update(HOME=home, PATH="/nonexistent")
            r = subprocess.run([sys.executable, str(XCRUN), "devicectl", "list", "devices"],
                               capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("needs pymobiledevice3", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


class DevicectlProcesses(unittest.TestCase):
    """`device info processes` maps pmd3's dvt proclist; `device process
    terminate` sends the pid to dvt kill."""

    def setUp(self):
        self._d = Devicectl()
        self._d.setUpClass() if hasattr(Devicectl, "setUpClass") else None

    def run_devicectl(self, *args, **kw):
        return self._d.run_devicectl(*args, **kw)

    def test_info_processes_maps_proclist(self):
        r, calls, doc = self.run_devicectl("device", "info", "processes", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "proclist", "--udid", UDID], calls)
        self.assertIn("4321  Example", r.stdout)
        self.assertIn("42  SpringBoard", r.stdout)
        procs = {p["processIdentifier"]: p for p in doc["result"]["processes"]}
        self.assertEqual(procs[4321]["bundleIdentifier"], "com.example.app")
        self.assertEqual(procs[42]["name"], "SpringBoard")

    def test_process_terminate_kills_the_pid(self):
        r, calls, doc = self.run_devicectl("device", "process", "terminate", "--device", UDID, "4321")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "kill", "4321", "--udid", UDID], calls)
        self.assertEqual(doc["info"]["outcome"], "success")

    def test_process_terminate_accepts_the_pid_flag(self):
        r, calls, _ = self.run_devicectl("device", "process", "terminate", "--device", UDID, "--pid", "42")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "kill", "42", "--udid", UDID], calls)

    def test_process_terminate_needs_a_pid(self):
        r, calls, _ = self.run_devicectl("device", "process", "terminate", "--device", UDID)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("pid", r.stderr.lower())


if __name__ == "__main__":
    unittest.main()
