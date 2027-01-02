"""linux-bin/xcrun devicectl: Xcode's physical-device CLI, routed to pymobiledevice3 (the tool device-run.sh drives)."""

import datetime
import json
import os
import plistlib
import shutil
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
     "UniqueDeviceID": "00008140-0011223344556677", "SerialNumber": "F2LXPHONE1",
     "UniqueChipID": 700001, "ConnectionType": "USB"},
    {"Identifier": "00008112-8899AABBCCDDEEFF", "DeviceClass": "iPad", "DeviceName": "Studio iPad",
     "BuildVersion": "23C55", "ProductVersion": "27.2", "ProductType": "iPad16,3",
     "UniqueDeviceID": "00008112-8899AABBCCDDEEFF", "SerialNumber": "DMPPAD0002",
     "UniqueChipID": 700002, "ConnectionType": "Network"},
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
_s = float(os.environ.get("FAKE_PMD3_SLEEP", "0") or 0)
if _s and os.environ.get("FAKE_PMD3_SLEEP_MATCH", "") in a:
    # Emit a parseable partial answer, then hang until the caller's timeout kills us —
    # the -t deadline must fail the command, not hand this to the handler.
    print('{"partial": true}', flush=True)
    import time
    time.sleep(_s)
if a[:2] == ["usbmux", "list"]:
    print(os.environ["FAKE_USBMUX"])
elif a[:2] == ["apps", "list"]:
    print(os.environ["FAKE_APPS"])
elif a[:3] == ["developer", "dvt", "launch"]:
    print("Process launched with pid 4321")
elif a[:3] == ["developer", "dvt", "proclist"]:
    print(os.environ["FAKE_PROCS"])
elif a[:3] == ["developer", "dvt", "is-running-pid"]:
    # The argv log already counts this call: answer "true" for FAKE_RUNNING_POLLS calls, then "false".
    n = int(os.environ.get("FAKE_RUNNING_POLLS", "0"))
    calls = open(os.environ["FAKE_PMD3_LOG"]).read().count("is-running-pid")
    print("true" if calls <= n else "false")
elif a[:2] == ["amfi", "developer-mode-status"]:
    if os.environ.get("FAKE_DEV_MODE_FAIL"):
        sys.stderr.write("ERROR: Developer Mode is not available on this device\\n")
        sys.exit(1)
    print(os.environ["FAKE_DEV_MODE"])
elif a[:4] == ["developer", "core-device", "screen-capture", "screenshot"]:
    with open(a[4], "wb") as f:
        f.write(b"\\x89PNG\\r\\n\\x1a\\nFAKE")
elif a[:3] == ["developer", "core-device", "sysdiagnose"]:
    # The real CLI declares OUTPUT exists=True: a not-yet-created path fails argument parsing.
    out = a[3]
    if not os.path.exists(out):
        sys.stderr.write(f"Invalid value: Path '{out}' does not exist.\\n")
        sys.exit(2)
    if os.path.isdir(out):
        out = os.path.join(out, "sysdiagnose_2026.12.18_04-00-00_fake.tar.gz")
    with open(out, "wb") as f:
        f.write(b"FAKESYSDIAGNOSE")
    print(f"sysdiagnose written to {out}")
elif a[:2] == ["notification", "post"]:
    pass
elif a[:2] == ["notification", "observe"]:
    # Two observations land quickly, then the listener runs on until killed.
    print(a[2], flush=True)
    print("com.example.other", flush=True)
    import time
    time.sleep(60)
elif a[:2] == ["provision", "list"]:
    print('[{"Name": "Dev Prov", "UUID": "3f2504e0-4f89-11d3-9a0c-0305e82c3301",'
          ' "ExpirationDate": "2027-01-01"}]')
elif a[:2] == ["profile", "list"]:
    print('{"ProfileMetadata": {"com.example.vpn": {"PayloadIdentifier": "com.example.vpn",'
          ' "UUID": "cfg-1"}}}')
elif a[:2] in (["provision", "remove"], ["profile", "remove"]):
    if "missing" in a[2]:
        sys.stderr.write("ERROR: profile not found on device\\n")
        sys.exit(1)
    print(f"removed {a[2]}")
elif a[:2] in (["provision", "install"], ["profile", "install"]):
    print(f"installed {a[2]}")
elif a[:3] == ["developer", "core-device", "get-lockstate"]:
    print('{"lockState": "unlocked"}')
elif a[:3] == ["developer", "core-device", "copy"]:
    text = sys.stdin.read()
    with open(os.environ["FAKE_PMD3_LOG"], "a") as f:
        f.write(json.dumps(["<stdin>", text]) + "\\n")
    print(f"copied {len(text)} chars")
elif a[:3] == ["developer", "core-device", "paste"]:
    sys.stdout.write("device clipboard text")
elif a[:3] == ["developer", "core-device", "user-interface-style"]:
    if len(a) > 3 and a[3] in ("dark", "light"):
        print(f"style set to {a[3]}")
    else:
        print('"dark"')
elif a[:3] == ["developer", "core-device", "rotate"]:
    print(json.dumps({"currentDeviceOrientation": "landscapeLeft",
                      "currentDeviceNonFlatOrientation": "landscapeLeft",
                      "currentDeviceOrientationLocked": False}))
elif a[:3] == ["developer", "core-device", "get-display-info"]:
    print(json.dumps([{"uniqueId": "disp1", "localizedName": "Built-in"}]))
elif a[:3] == ["developer", "core-device", "get-auth-listing-identifiers"]:
    print(json.dumps({"ECID": 123, "SerialNumber": "X1"}))
elif a[:4] == ["developer", "core-device", "location", "available-scenarios"]:
    print(json.dumps({"scenarios": [{"name": "freeway-drive"}]}))
elif a[:2] == ["developer", "simulate-location"]:
    if a[2] == "play":
        # Record the replayed GPX (the timing contract lives in its trackpoints).
        with open(os.environ["FAKE_PMD3_LOG"], "a") as f:
            f.write(json.dumps(["<gpx>", open(a[3]).read()]) + "\\n")
    print(f"location {a[2]}")
elif a[:2] in (["lockdown", "pair"], ["lockdown", "unpair"]):
    print(f"{a[1]}ed")
elif a[:2] == ["lockdown", "device-name"]:
    print(f"name is now {a[2]}")
elif a[:2] == ["springboard", "orientation"]:
    print("1")
elif a[:3] == ["developer", "core-device", "list-directory"]:
    tree = {".": ["sub", "file.txt"], "sub": ["inner.log", "up.lnk"], "empty": [],
            "up.lnk": ["up.lnk"]}
    # a path that forever contains a same-named child directory: the depth cap bound
    print(json.dumps(tree.get(a[4], ["cycle"] if a[4].endswith("cycle") else [])))
elif a[:3] == ["developer", "core-device", "stat"]:
    if a[4].endswith(".lnk"):
        ft = "link" if "--no-follow-symlinks" in a else "directory"
    else:
        ft = "directory" if a[4].endswith(("sub", "cycle")) else "regular"
    print(json.dumps({"fileType": ft}))
elif a[:3] == ["developer", "core-device", "fetch-app-icon"]:
    with open(a[4], "wb") as f:
        f.write(b"png")
elif a[:2] == ["diagnostics", "restart"]:
    if "--reconnect" in a:
        print(f"Device Reconnected ({a[a.index('--udid') + 1]}).")
elif a[:2] == ["companion", "list"]:
    print(json.dumps([{"DeviceName": "Joshua's Watch", "GizmoUDID": "watch-udid-1",
                       "ProductType": "Watch6,8"},
                      {"DeviceName": "Beats Fit", "GizmoUDID": "buds-udid-2",
                       "ProductType": "BeatsFitPro1,1"}]))
elif a[:2] == ["profile", "erase-device"]:
    print("erase requested")
elif a[:2] == ["mounter", "auto-mount"]:
    print("DeveloperDiskImage already mounted")
elif a == ["ddi-update-cache"]:
    import plistlib
    home = os.path.expanduser("~")
    legacy = os.path.join(home, ".pymobiledevice3")
    xdg = os.environ.get("XDG_DATA_HOME")
    base = xdg if xdg and os.path.isabs(xdg) else os.path.join(home, ".local/share")
    pmd_home = legacy if os.path.isdir(legacy) else os.path.join(base, "pymobiledevice3")
    ddi = os.path.join(pmd_home, "Xcode_iOS_DDI_Personalized")
    os.makedirs(ddi, exist_ok=True)
    with open(os.path.join(ddi, "BuildManifest.plist"), "wb") as f:
        plistlib.dump({"ProductBuildVersion": os.environ.get("FAKE_DDI_BUILD", "23A999"),
                       "ProductVersion": os.environ.get("FAKE_DDI_IOS", "27.2")}, f)
    print("ddi cache updated")
elif a[:2] == ["remote", "rsd-info"]:
    print(json.dumps({"Properties": {"UniqueDeviceID": "dev-udid", "ProductType": "iPhone15,2"},
                      "Services": {"com.apple.dt.deviceinfo": {"Port": 62078},
                                   "com.apple.instruments.remoteserver": {"Port": 62077}}}))
"""

# `pymobiledevice3 developer dvt proclist`: the instrumented runningProcesses records.
PROCS_LIST = [
    {"pid": 0, "name": "kernel_task", "isApplication": False},
    {"pid": 4321, "name": "Example", "realAppName": "Example", "bundleIdentifier": "com.example.app",
     "isApplication": True, "startDate": "2026-12-17 19:50:00 +0000"},
    {"pid": 42, "name": "SpringBoard", "isApplication": False},
]


class Devicectl(unittest.TestCase):
    def run_devicectl(self, *args, fail=False, silent_fail=False, json_output=True, dev_mode="true",
                      dev_mode_fail=False, running_polls=0, stdin_text=None, procs=None,
                      sleep=0, sleep_match="", usbmux=None):
        with tempfile.TemporaryDirectory() as tmp:
            pmd3 = Path(tmp) / "pymobiledevice3"
            pmd3.write_text(FAKE)
            pmd3.chmod(0o755)
            log = Path(tmp) / "log"
            out = Path(tmp) / "out.json"
            env = {**os.environ, "PYMOBILEDEVICE3": str(pmd3), "FAKE_PMD3_LOG": str(log),
                   "FAKE_USBMUX": json.dumps(usbmux if usbmux is not None else USBMUX_LIST),
                   "FAKE_APPS": json.dumps(APPS_LIST),
                   "FAKE_PROCS": json.dumps(procs if procs is not None else PROCS_LIST),
                   "FAKE_DEV_MODE": dev_mode,
                   "FAKE_RUNNING_POLLS": str(running_polls)}
            if fail:
                env["FAKE_PMD3_FAIL"] = "1"
            if silent_fail:
                env["FAKE_PMD3_SILENT_FAIL"] = "1"
            if dev_mode_fail:
                env["FAKE_DEV_MODE_FAIL"] = "1"
            if sleep:
                env["FAKE_PMD3_SLEEP"] = str(sleep)
                env["FAKE_PMD3_SLEEP_MATCH"] = sleep_match
            # The verb, then --json-output: after a launch's app it would be the app's own argument.
            n = 4 if args[:3] == ("device", "simulate", "location") else (
                2 if args[0] in ("list", "manage") else 3)
            args = [a.replace("{out}", str(out)) for a in args]
            argv = [str(XCRUN), "devicectl", *args[:n], *(["--json-output", str(out)] if json_output else []),
                    *args[n:]]
            r = subprocess.run(argv, capture_output=True, text=True, env=env, input=stdin_text,
                               cwd=tmp)
            calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            doc = json.loads(out.read_text()) if out.exists() else None
            self.last_tmp_files = {p.name for p in Path(tmp).iterdir()}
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

    def test_a_flag_with_an_equals_value_counts_by_name(self):
        # `--terminate-existing=x` is the flag --terminate-existing; its =x is not part of the name.
        r, calls, _ = self.run_devicectl("device", "process", "launch", "--device", UDID,
                                       "--terminate-existing=yes", "com.example.app")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--kill-existing", calls[0])

    def test_environment_variables_must_be_a_json_object(self):
        r, calls, _ = self.run_devicectl("device", "process", "launch", "--device", UDID,
                                       "--environment-variables", "[1,2]", "com.example.app")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("JSON object", r.stderr)

    def test_an_unwritable_json_output_fails_with_a_named_error(self):
        r, calls, _ = self.run_devicectl("device", "uninstall", "app", "--device", UDID, "com.example.app",
                                       "-j", "/nonexistent-dir-xyz/out.json")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot write --json-output", r.stderr)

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
        r, calls, _ = self.run_devicectl("device", "info", "mountpoint", "--device", UDID,
                                        json_output=False)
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
    terminate` sends SIGTERM via dvt signal (SIGKILL on --kill)."""

    def setUp(self):
        self._d = Devicectl()
        self._d.setUpClass() if hasattr(Devicectl, "setUpClass") else None

    def run_devicectl(self, *args, **kw):
        return self._d.run_devicectl(*args, **kw)

    def test_info_processes_maps_proclist(self):
        r, calls, doc = self.run_devicectl("device", "info", "processes", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "proclist", "--udid", UDID], calls)
        self.assertIn("0  kernel_task", r.stdout)
        self.assertIn("4321  Example", r.stdout)
        self.assertIn("42  SpringBoard", r.stdout)
        procs = {p["processIdentifier"]: p for p in doc["result"]["runningProcesses"]}
        self.assertEqual(procs[0]["processIdentifier"], 0)
        self.assertEqual(procs[4321]["bundleIdentifier"], "com.example.app")
        self.assertEqual(procs[42]["name"], "SpringBoard")

    def test_process_terminate_signals_the_pid(self):
        r, calls, doc = self.run_devicectl("device", "process", "terminate", "--device", UDID, "4321")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "signal", "4321", "--signal-name", "TERM", "--udid", UDID],
                      calls)
        self.assertEqual(doc["info"]["outcome"], "success")

    def test_process_terminate_kill_flag_sends_sigkill(self):
        r, calls, _ = self.run_devicectl("device", "process", "terminate", "--device", UDID, "--pid",
                                       "42", "--kill")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "kill", "42", "--udid", UDID], calls)

    def test_process_terminate_accepts_the_pid_flag(self):
        r, calls, _ = self.run_devicectl("device", "process", "terminate", "--device", UDID, "--pid", "42")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "signal", "42", "--signal-name", "TERM", "--udid", UDID],
                      calls)

    def test_process_terminate_needs_a_numeric_pid(self):
        r, calls, _ = self.run_devicectl("device", "process", "terminate", "--device", UDID, "abc")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("numeric pid", r.stderr)
        self.assertNotIn("terminated", r.stdout)

    def test_process_terminate_needs_a_pid(self):
        r, calls, _ = self.run_devicectl("device", "process", "terminate", "--device", UDID)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("pid", r.stderr.lower())


class DevicectlProcessControl(unittest.TestCase):
    """`device process signal/suspend/resume` send signals through dvt signal;
    `device process awaitTermination` polls dvt is-running-pid until the process is gone."""

    def setUp(self):
        self._d = Devicectl()

    def run_devicectl(self, *args, **kw):
        return self._d.run_devicectl(*args, **kw)

    def test_process_signal_sends_a_named_signal(self):
        r, calls, doc = self.run_devicectl("device", "process", "signal", "--device", UDID,
                                         "-p", "4321", "-s", "SIGUSR1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "signal", "4321", "--signal-name", "USR1", "--udid", UDID],
                      calls)
        self.assertIn("SIGUSR1", r.stdout)
        self.assertEqual(doc["result"]["signalled"],
                         {"processIdentifier": 4321, "signal": "SIGUSR1"})

    def test_process_signal_accepts_a_bare_name(self):
        r, calls, _ = self.run_devicectl("device", "process", "signal", "--device", UDID,
                                       "-p", "42", "--signal", "term")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "signal", "42", "--signal-name", "TERM", "--udid", UDID],
                      calls)

    def test_process_signal_accepts_a_number(self):
        r, calls, _ = self.run_devicectl("device", "process", "signal", "--device", UDID,
                                       "4321", "-s", "9")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "signal", "4321", "9", "--udid", UDID], calls)

    def test_process_signal_needs_the_signal_option(self):
        r, calls, _ = self.run_devicectl("device", "process", "signal", "--device", UDID, "-p", "4321")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--signal", r.stderr)

    def test_process_signal_refuses_an_unknown_name(self):
        r, calls, _ = self.run_devicectl("device", "process", "signal", "--device", UDID,
                                       "-p", "4321", "-s", "NOSUCHSIG")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("unknown signal", r.stderr)

    def test_process_signal_accepts_darwin_only_names(self):
        # Host signal.Signals lacks EMT/INFO; the device table is Darwin's 1-31.
        for name in ("SIGEMT", "siginfo", "INFO"):
            r, calls, _ = self.run_devicectl(
                "device", "process", "signal", "--device", UDID, "-p", "7777", "-s", name)
            self.assertEqual(r.returncode, 0, f"{name}: {r.stderr}")
            want = name.upper().removeprefix("SIG")
            self.assertIn(["developer", "dvt", "signal", "7777", "--signal-name", want,
                           "--udid", UDID], calls)

    def test_process_signal_refuses_linux_only_names(self):
        # PWR/STKFLT/RTMIN exist on host Linux but not on the phone — the call would fail there.
        for name in ("SIGPWR", "SIGSTKFLT", "SIGRTMIN", "SIGRTMAX"):
            r, calls, _ = self.run_devicectl(
                "device", "process", "signal", "--device", UDID, "-p", "7777", "-s", name)
            self.assertNotEqual(r.returncode, 0, name)
            self.assertIn("unknown signal", r.stderr)

    def test_process_signal_needs_a_pid(self):
        r, calls, _ = self.run_devicectl("device", "process", "signal", "--device", UDID,
                                       "-s", "TERM")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("pid", r.stderr.lower())

    def test_process_suspend_sends_sigstop(self):
        r, calls, doc = self.run_devicectl("device", "process", "suspend", "--device", UDID, "4321")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "signal", "4321", "--signal-name", "STOP", "--udid", UDID],
                      calls)
        self.assertIn("Process 4321 suspended.", r.stdout)
        self.assertEqual(doc["result"]["signalled"]["signal"], "SIGSTOP")

    def test_process_resume_sends_sigcont(self):
        r, calls, _ = self.run_devicectl("device", "process", "resume", "--device", UDID,
                                       "--pid", "4321")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["developer", "dvt", "signal", "4321", "--signal-name", "CONT", "--udid", UDID],
                      calls)
        self.assertIn("Process 4321 resumed.", r.stdout)

    def test_await_termination_returns_once_the_process_is_gone(self):
        r, calls, doc = self.run_devicectl("device", "process", "awaitTermination", "--device", UDID,
                                         "-p", "4321")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "dvt", "is-running-pid", "4321", "--udid", UDID]])
        self.assertIn("Process 4321 terminated.", r.stdout)
        self.assertEqual(doc["result"]["terminated"], {"processIdentifier": 4321})

    def test_await_termination_polls_until_the_process_exits(self):
        r, calls, _ = self.run_devicectl("device", "process", "awaitTermination", "--device", UDID,
                                       "-p", "4321", running_polls=2)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "dvt", "is-running-pid", "4321", "--udid", UDID]] * 3)

    def test_await_termination_honors_the_timeout(self):
        r, calls, doc = self.run_devicectl("device", "process", "awaitTermination", "--device", UDID,
                                         "-p", "4321", "--timeout", "0", running_polls=99)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [["developer", "dvt", "is-running-pid", "4321", "--udid", UDID]])
        self.assertIn("timed out", r.stderr)
        self.assertEqual(doc["info"]["outcome"], "failed")

    def test_await_termination_needs_a_numeric_timeout(self):
        r, calls, _ = self.run_devicectl("device", "process", "awaitTermination", "--device", UDID,
                                       "-p", "4321", "-t", "soon")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("numeric --timeout", r.stderr)

    def test_await_termination_needs_a_pid(self):
        r, calls, _ = self.run_devicectl("device", "process", "awaitTermination", "--device", UDID)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("pid", r.stderr.lower())


class DevicectlCopy(unittest.TestCase):
    """`device copy to/from` maps house_arrest `apps push/pull` for
    appDataContainer, and afc `push/pull` (/var/mobile/Media) for mobileData."""

    def setUp(self):
        self._d = Devicectl()

    def run_devicectl(self, *args, **kw):
        return self._d.run_devicectl(*args, **kw)

    def test_copy_to_an_app_container_routes_to_apps_push(self):
        r, calls, doc = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--domain-type", "appDataContainer",
            "--domain-identifier", "com.example.app", "--source", "/tmp/in.log", "--destination", "logs/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["apps", "push", "com.example.app", "/tmp/in.log", "logs/", "--udid", UDID], calls)
        self.assertEqual(doc["info"]["outcome"], "success")

    def test_copy_from_an_app_container_routes_to_apps_pull(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "from", "--device", UDID, "--domain-type", "appDataContainer",
            "--domain-identifier", "com.example.app", "--source", "logs/out.log", "--destination", "/tmp/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["apps", "pull", "com.example.app", "logs/out.log", "/tmp/", "--udid", UDID], calls)
        self.assertIn("Copied logs/out.log to /tmp/", r.stdout)

    def test_copy_via_mobile_data_routes_to_afc(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--domain-type", "mobileData",
            "--source", "/tmp/photo.jpg", "--destination", "DCIM/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["afc", "push", "/tmp/photo.jpg", "DCIM/", "--udid", UDID], calls)

    def test_mobile_data_copy_warns_a_domain_identifier_is_ignored(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--domain-type", "mobileData",
            "--domain-identifier", "com.example.app",
            "--source", "/tmp/photo.jpg", "--destination", "DCIM/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["afc", "push", "/tmp/photo.jpg", "DCIM/", "--udid", UDID], calls)
        self.assertIn("--domain-identifier com.example.app is ignored for mobileData", r.stderr)

    def test_app_container_copy_needs_the_bundle_identifier(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--domain-type", "appDataContainer",
            "--source", "x", "--destination", "y")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("domain-identifier", r.stderr)

    def test_an_unrouted_domain_type_says_so(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--domain-type", "crashReports",
            "--source", "x", "--destination", "y")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("crashReports", r.stderr)
        self.assertIn("temporary", r.stderr)  # Apple's real unrouted domain list is named
        self.assertIn("appGroupDataContainer", r.stderr)

    def test_copy_needs_a_source(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--destination", "y")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--source", r.stderr)

    def test_copy_from_crash_logs_routes_to_crash_pull(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "from", "--device", UDID, "--domain-type", "systemCrashLogs",
            "--source", "Retired/Example-2026-12-18.ips", "--destination", "/tmp/crashes/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["crash", "pull", "/tmp/crashes/", "Retired/Example-2026-12-18.ips",
                       "--udid", UDID], calls)
        self.assertIn("Copied Retired/Example-2026-12-18.ips to /tmp/crashes/", r.stdout)

    def test_copy_from_crash_logs_defaults_to_the_working_directory(self):
        # devicectl brackets --destination on copy from: missing it lands at the domain root.
        r, calls, _ = self.run_devicectl(
            "device", "copy", "from", "--device", UDID, "--domain-type", "systemCrashLogs",
            "--source", "/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["crash", "pull", ".", "/", "--udid", UDID], calls)

    def test_copy_to_crash_logs_is_refused_as_read_only(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--domain-type", "systemCrashLogs",
            "--source", "/tmp/x.ips", "--destination", "/")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("read-only", r.stderr)

    def test_crash_logs_copy_warns_a_domain_identifier_is_ignored(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "from", "--device", UDID, "--domain-type", "systemCrashLogs",
            "--domain-identifier", "com.example.app",
            "--source", "x.ips", "--destination", "/tmp/")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--domain-identifier com.example.app is ignored for systemCrashLogs", r.stderr)

    def test_copy_without_a_destination_lands_at_the_domain_root(self):
        # devicectl brackets --destination on copy to as well: the container's own root.
        r, calls, _ = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--domain-type", "appDataContainer",
            "--domain-identifier", "com.example.app", "--source", "/tmp/in.log")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(["apps", "push", "com.example.app", "/tmp/in.log", ".", "--udid", UDID], calls)


class DevicectlInfoDetails(unittest.TestCase):
    """`device info details`: the phone's own report in Apple's three property groups, with the
    Developer Mode the phone's amfi service answers."""

    def setUp(self):
        self._d = Devicectl()

    def run_devicectl(self, *args, **kw):
        return self._d.run_devicectl(*args, **kw)

    def test_details_reports_the_device_and_its_developer_mode(self):
        r, calls, doc = self.run_devicectl("device", "info", "details", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["usbmux", "list"], ["amfi", "developer-mode-status", "--udid", UDID]])
        res = doc["result"]
        self.assertEqual(res["identifier"], UDID)
        self.assertEqual(res["hardwareProperties"]["udid"], UDID)
        self.assertEqual(res["hardwareProperties"]["productType"], "iPhone18,1")
        self.assertEqual(res["hardwareProperties"]["deviceType"], "iPhone")
        self.assertEqual(res["hardwareProperties"]["platform"], "iOS")
        self.assertEqual(res["deviceProperties"]["osVersionNumber"], "27.2")
        self.assertEqual(res["deviceProperties"]["osBuildUpdate"], "23C55")
        self.assertEqual(res["deviceProperties"]["developerModeStatus"], "enabled")
        self.assertEqual(res["connectionProperties"]["transportType"], "wired")
        self.assertIn("Current device information:", r.stdout)
        self.assertIn("developerModeStatus: enabled", r.stdout)
        self.assertIn("osVersionNumber: 27.2", r.stdout)

    def test_details_finds_the_device_by_its_name(self):
        r, calls, doc = self.run_devicectl("device", "info", "details", "--device", "Josh's iPhone")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["usbmux", "list"], ["amfi", "developer-mode-status", "--udid", UDID]])
        self.assertEqual(doc["result"]["identifier"], UDID)

    def test_details_says_disabled_when_developer_mode_is_off(self):
        r, _, doc = self.run_devicectl("device", "info", "details", "--device", UDID, dev_mode="false")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(doc["result"]["deviceProperties"]["developerModeStatus"], "disabled")

    def test_details_says_unknown_when_the_phone_cannot_answer(self):
        r, calls, doc = self.run_devicectl("device", "info", "details", "--device", UDID, dev_mode_fail=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(doc["result"]["deviceProperties"]["developerModeStatus"], "unknown")

    def test_details_refuses_a_device_it_cannot_find(self):
        r, calls, doc = self.run_devicectl("device", "info", "details", "--device", "00008030-nope")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [["usbmux", "list"]])
        self.assertEqual(doc["info"]["outcome"], "failed")
        self.assertIn("The specified device was not found",
                      doc["error"]["userInfo"]["NSLocalizedDescription"]["string"])

    def test_details_refuses_an_ambiguous_name_like_the_other_verbs(self):
        two = [dict(d, DeviceName="Lab iPad") for d in USBMUX_LIST]
        r, calls, doc = self.run_devicectl("device", "info", "details", "--device", "Lab iPad",
                                         usbmux=two)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [["usbmux", "list"]])
        self.assertIn("matches 2 devices", r.stderr)


class DevicectlCaptureScreenshot(unittest.TestCase):
    """`device capture screenshot`: Apple's CoreDevice screen capture (the service devicectl itself
    drives), through pymobiledevice3's `developer core-device screen-capture screenshot`."""

    def setUp(self):
        self._d = Devicectl()

    def run_devicectl(self, *args, **kw):
        return self._d.run_devicectl(*args, **kw)

    def capture(self, tmp, *extra):
        out = str(Path(tmp) / "shot.png")
        r, calls, doc = self.run_devicectl("device", "capture", "screenshot", "--device", UDID,
                                           "--destination", out, *extra)
        return r, calls, doc, out

    def test_the_screenshot_is_captured_to_the_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, calls, doc, out = self.capture(tmp)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(calls, [["developer", "core-device", "screen-capture", "screenshot", out,
                                      "--udid", UDID]])
            self.assertEqual(Path(out).read_bytes()[:4], b"\x89PNG")
            self.assertIn(out, r.stdout)
            self.assertEqual(doc["info"]["outcome"], "success")

    def test_the_destination_option_is_required(self):
        r, calls, _ = self.run_devicectl("device", "capture", "screenshot", "--device", UDID)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--destination", r.stderr)

    def test_a_destination_that_is_not_a_png_is_refused(self):
        # Apple refuses the wrong extension rather than coercing it; so does the stand-in.
        with tempfile.TemporaryDirectory() as tmp:
            r, calls, _ = self.run_devicectl("device", "capture", "screenshot", "--device", UDID,
                                             "--destination", str(Path(tmp) / "shot.jpg"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn(".png", r.stderr)

    def test_a_destination_outside_an_existing_directory_is_refused(self):
        r, calls, _ = self.run_devicectl("device", "capture", "screenshot", "--device", UDID,
                                         "--destination", "/no-such-dir/shot.png")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("directory", r.stderr)

    def test_another_display_is_refused_not_silently_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, calls, _doc, _out = self.capture(tmp, "--display-unique-id", "LCD-2")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--display-unique-id", r.stderr)


class DevicectlSysdiagnose(unittest.TestCase):
    """`device sysdiagnose`: the device's diagnostic archive through the same CoreDevice sysdiagnose
    service devicectl drives, here pymobiledevice3's `developer core-device sysdiagnose`."""

    def setUp(self):
        self._d = Devicectl()

    def run_devicectl(self, *args, **kw):
        return self._d.run_devicectl(*args, **kw)

    def test_sysdiagnose_routes_to_the_core_device_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "sysdiagnose.tar.gz")
            r, calls, doc = self.run_devicectl(
                "device", "sysdiagnose", "-j", "{out}", "--device", UDID, "--destination", dst,
                json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "sysdiagnose", dst, "--udid", UDID]])
        self.assertEqual(doc["info"]["outcome"], "success")
        self.assertEqual(doc["result"]["sysdiagnosePath"], dst)
        self.assertIn(f"Gathered sysdiagnose to {dst}.", r.stdout)

    def test_a_new_file_destination_is_created_for_the_service(self):
        # pmd3's OUTPUT arg is exists=True: without the fix the call fails argument parsing.
        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "new-parent", "sysdiagnose.tar.gz")
            r, calls, doc = self.run_devicectl(
                "device", "sysdiagnose", "-j", "{out}", "--device", UDID, "--destination", dst,
                json_output=False)
            landed = os.path.exists(dst) and Path(dst).read_bytes() == b"FAKESYSDIAGNOSE"
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "sysdiagnose", dst, "--udid", UDID]])
        self.assertTrue(landed)
        self.assertEqual(doc["result"]["sysdiagnosePath"], dst)

    def test_a_new_directory_destination_is_created_for_the_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "fresh-diag-out")
            r, calls, doc = self.run_devicectl(
                "device", "sysdiagnose", "-j", "{out}", "--device", UDID, "--destination", dst,
                json_output=False)
            landed = os.path.exists(
                os.path.join(dst, "sysdiagnose_2026.12.18_04-00-00_fake.tar.gz"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "sysdiagnose", dst, "--udid", UDID]])
        self.assertTrue(landed)

    def test_a_missing_destination_uses_a_unique_temporary_directory(self):
        r, calls, doc = self.run_devicectl(
            "device", "sysdiagnose", "-j", "{out}", "--device", UDID, json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        dst = doc["result"]["sysdiagnosePath"]
        self.assertTrue(os.path.isdir(dst), dst)
        self.assertTrue(os.path.basename(dst).startswith("devicectl-sysdiagnose-"), dst)
        self.assertEqual(calls[0][3], dst)
        self.assertTrue(os.path.exists(os.path.join(dst, "sysdiagnose_2026.12.18_04-00-00_fake.tar.gz")))
        shutil.rmtree(dst)

    def test_gather_full_logs_is_refused_not_silently_dropped(self):
        r, calls, doc = self.run_devicectl(
            "device", "sysdiagnose", "-j", "{out}", "--device", UDID, "--gather-full-logs",
            json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--gather-full-logs", r.stderr)
        self.assertEqual(doc["info"]["outcome"], "failed")

    def test_dry_run_only_is_refused_not_silently_dropped(self):
        r, calls, doc = self.run_devicectl(
            "device", "sysdiagnose", "-j", "{out}", "--device", UDID, "--dry-run-only",
            json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--dry-run-only", r.stderr)
        self.assertEqual(doc["info"]["outcome"], "failed")

    def test_json_output_to_stdout_is_refused_like_apples(self):
        r, calls, _ = self.run_devicectl(
            "device", "sysdiagnose", "-j", "-", "--device", UDID, json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--json-output -", r.stderr)
        Path("-").unlink(missing_ok=True)  # devicectl_finish writes the error doc to a literal `-`

    def test_a_device_error_reaches_the_json(self):
        r, calls, doc = self.run_devicectl(
            "device", "sysdiagnose", "-j", "{out}", "--device", UDID, fail=True, json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(doc["info"]["outcome"], "failed")
        self.assertIn("Device is not connected",
                      doc["error"]["userInfo"]["NSLocalizedDescription"]["string"])


class DevicectlNotification(unittest.TestCase):
    """`device notification post/observe`: Darwin notifications through the device's
    notification_proxy, as `pymobiledevice3 notification post|observe`."""

    def setUp(self):
        self._d = Devicectl()

    def run_devicectl(self, *args, **kw):
        return self._d.run_devicectl(*args, **kw)

    def test_post_sends_each_name_positionally(self):
        r, calls, doc = self.run_devicectl(
            "device", "notification", "post", "-j", "{out}", "--device", UDID,
            "--name", "com.example.first", "--name", "com.example.second", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["notification", "post", "com.example.first", "com.example.second",
                                  "--udid", UDID]])
        self.assertEqual(doc["result"]["postedNotifications"],
                         ["com.example.first", "com.example.second"])
        self.assertIn("com.example.first", r.stdout)

    def test_post_needs_a_name(self):
        r, calls, doc = self.run_devicectl(
            "device", "notification", "post", "-j", "{out}", "--device", UDID, json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--name", r.stderr)
        self.assertEqual(doc["info"]["outcome"], "failed")

    def test_observe_reports_what_arrived_before_the_session_timeout(self):
        r, calls, doc = self.run_devicectl(
            "device", "notification", "observe", "-j", "{out}", "--device", UDID,
            "--name", "com.example.first", "--session-timeout", "1", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["notification", "observe", "com.example.first", "--udid", UDID]])
        self.assertEqual(doc["result"]["observedNotifications"],
                         ["com.example.first", "com.example.other"])
        self.assertIn("com.example.other", r.stdout)

    def test_observe_needs_a_name(self):
        r, calls, _ = self.run_devicectl(
            "device", "notification", "observe", "-j", "{out}", "--device", UDID,
            "--session-timeout", "1", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--name", r.stderr)

    def test_observe_refuses_a_session_timeout_not_below_timeout(self):
        r, calls, _ = self.run_devicectl(
            "device", "notification", "observe", "-j", "{out}", "--device", UDID,
            "--name", "com.example.first", "--session-timeout", "30", "--timeout", "30",
            json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--session-timeout", r.stderr)
        self.assertIn("--timeout", r.stderr)

    def test_observe_refuses_a_nonpositive_session_timeout(self):
        r, calls, _ = self.run_devicectl(
            "device", "notification", "observe", "-j", "{out}", "--device", UDID,
            "--name", "com.example.first", "--session-timeout", "0", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--session-timeout", r.stderr)


class DevicectlProfile(Devicectl):
    PROV_UUID = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"

    def _profiles(self, *names):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return {n: (p := os.path.join(tmp.name, n)) and Path(p).touch() or p for n in names}

    def test_install_routes_a_mobileprovision_to_misagent(self):
        f = self._profiles("dev.mobileprovision")["dev.mobileprovision"]
        r, calls, doc = self.run_devicectl(
            "device", "profile", "install", "-j", "{out}", "--device", UDID, f, json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["provision", "install", f, "--udid", UDID]])
        self.assertEqual(doc["result"]["installedProfiles"], [{"path": f, "type": "provisioning"}])

    def test_install_routes_a_mobileconfig_to_mobileconfig_service(self):
        f = self._profiles("vpn.mobileconfig")["vpn.mobileconfig"]
        r, calls, doc = self.run_devicectl(
            "device", "profile", "install", "-j", "{out}", "--device", UDID, f, json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["profile", "install", f, "--udid", UDID]])
        self.assertEqual(doc["result"]["installedProfiles"], [{"path": f, "type": "configuration"}])

    def test_install_type_forces_the_route_for_an_unknown_suffix(self):
        f = self._profiles("corp.profile")["corp.profile"]
        r, calls, _ = self.run_devicectl(
            "device", "profile", "install", "-j", "{out}", "--device", UDID, f,
            "--type", "provisioning", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["provision", "install", f, "--udid", UDID]])

    def test_install_refuses_an_unknown_suffix_without_type(self):
        f = self._profiles("corp.profile")["corp.profile"]
        r, calls, _ = self.run_devicectl(
            "device", "profile", "install", "-j", "{out}", "--device", UDID, f, json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--type", r.stderr)

    def test_install_refuses_a_missing_file_before_any_service_call(self):
        r, calls, _ = self.run_devicectl(
            "device", "profile", "install", "-j", "{out}", "--device", UDID,
            "/nonexistent/x.mobileconfig", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])

    def test_install_refuses_no_replace_existing(self):
        f = self._profiles("vpn.mobileconfig")["vpn.mobileconfig"]
        r, calls, _ = self.run_devicectl(
            "device", "profile", "install", "-j", "{out}", "--device", UDID, f,
            "--no-replace-existing", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--no-replace-existing", r.stderr)

    def test_type_rejects_an_unknown_value(self):
        r, calls, _ = self.run_devicectl(
            "device", "profile", "list", "-j", "{out}", "--device", UDID,
            "--type", "wifi", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])

    def test_list_unites_both_profile_stores(self):
        r, calls, doc = self.run_devicectl(
            "device", "profile", "list", "-j", "{out}", "--device", UDID, json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["provision", "list", "--udid", UDID],
                                 ["profile", "list", "--udid", UDID]])
        self.assertEqual(doc["result"]["provisioningProfiles"][0]["UUID"], self.PROV_UUID)
        self.assertIn("com.example.vpn", r.stdout)
        self.assertIn("Dev Prov", r.stdout)

    def test_list_type_filters_to_one_store(self):
        r, calls, _ = self.run_devicectl(
            "device", "profile", "list", "-j", "{out}", "--device", UDID,
            "--type", "provisioning", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["provision", "list", "--udid", UDID]])

    def test_remove_routes_a_uuid_to_misagent(self):
        r, calls, doc = self.run_devicectl(
            "device", "profile", "remove", "-j", "{out}", "--device", UDID,
            self.PROV_UUID, json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["provision", "remove", self.PROV_UUID, "--udid", UDID]])
        self.assertEqual(doc["result"]["removedProfiles"],
                         [{"identifier": self.PROV_UUID, "type": "provisioning"}])

    def test_remove_routes_a_payload_identifier_to_mobileconfig(self):
        r, calls, doc = self.run_devicectl(
            "device", "profile", "remove", "-j", "{out}", "--device", UDID,
            "com.example.vpn", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["profile", "remove", "com.example.vpn", "--udid", UDID]])
        self.assertEqual(doc["result"]["removedProfiles"],
                         [{"identifier": "com.example.vpn", "type": "configuration"}])

    def test_remove_fails_without_force_when_the_profile_is_not_found(self):
        r, _, _ = self.run_devicectl(
            "device", "profile", "remove", "-j", "{out}", "--device", UDID,
            "com.example.missing", json_output=False)
        self.assertNotEqual(r.returncode, 0)

    def test_force_removal_warns_and_continues_past_a_not_found(self):
        r, calls, doc = self.run_devicectl(
            "device", "profile", "remove", "-j", "{out}", "--device", UDID,
            "com.example.missing", "com.example.vpn", "--force-removal", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--force-removal", r.stderr)
        self.assertEqual(doc["result"]["removedProfiles"],
                         [{"identifier": "com.example.vpn", "type": "configuration"}])


class DevicectlDeviceState(Devicectl):
    def test_lockstate_routes_to_core_device_and_passes_the_answer_through(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "lockState", "-j", "{out}", "--device", UDID, json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "get-lockstate", "--udid", UDID]])
        self.assertEqual(doc["result"]["lockState"], {"lockState": "unlocked"})
        self.assertIn("unlocked", r.stdout)

    def test_reboot_routes_to_diagnostics_restart(self):
        r, calls, doc = self.run_devicectl(
            "device", "reboot", "-j", "{out}", "--device", UDID, json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["diagnostics", "restart", "--udid", UDID]])
        self.assertIn("Rebooted device", r.stdout)

    def test_reboot_wait_for_device_maps_to_reconnect(self):
        r, calls, _ = self.run_devicectl(
            "device", "reboot", "-j", "{out}", "--device", UDID, "--wait-for-device",
            json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["diagnostics", "restart", "--udid", UDID, "--reconnect"]])
        self.assertIn("Device Reconnected", r.stdout)

    def test_reboot_accepts_style_full(self):
        r, calls, _ = self.run_devicectl(
            "device", "reboot", "-j", "{out}", "--device", UDID, "--style", "full",
            json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["diagnostics", "restart", "--udid", UDID]])

    def test_reboot_refuses_style_userspace(self):
        r, calls, _ = self.run_devicectl(
            "device", "reboot", "-j", "{out}", "--device", UDID, "--style", "userspace",
            json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--style", r.stderr)


class DevicectlPasteboard(Devicectl):
    def test_copy_sends_stdin_text_to_the_pasteboard_service(self):
        r, calls, doc = self.run_devicectl(
            "device", "pasteboard", "copy", "-j", "{out}", "--device", UDID,
            stdin_text="hello clipboard")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "copy", "--udid", UDID],
                                 ["<stdin>", "hello clipboard"]])
        self.assertEqual(doc["result"], {"pasteboardItems": [{"uti": "public.utf8-plain-text"}]})

    def test_copy_file_contents_become_the_pasteboard_text(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("file text")
        try:
            r, calls, _ = self.run_devicectl(
                "device", "pasteboard", "copy", "-j", "{out}", "--device", UDID,
                "--file", f.name)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(calls, [["developer", "core-device", "copy", "--udid", UDID],
                                     ["<stdin>", "file text"]])
        finally:
            os.unlink(f.name)

    def test_copy_named_pasteboard_passes_through(self):
        r, calls, _ = self.run_devicectl(
            "device", "pasteboard", "copy", "-j", "{out}", "--device", UDID,
            "--device-pasteboard", "com.apple.find", stdin_text="x")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "copy", "--udid", UDID,
                                  "--pasteboard", "com.apple.find"],
                                 ["<stdin>", "x"]])

    def test_copy_text_starting_with_a_dash_is_not_misparsed(self):
        # wG1 CHANGES on #249: a leading "-" used to parse as a pmd3 option.
        r, calls, _ = self.run_devicectl(
            "device", "pasteboard", "copy", "-j", "{out}", "--device", UDID,
            stdin_text="- item --pasteboard")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls[-1], ["<stdin>", "- item --pasteboard"])

    def test_copy_accepts_a_nul_byte_in_the_text(self):
        # wG1 CHANGES on #249: NUL in argv raised ValueError out of subprocess.
        r, calls, _ = self.run_devicectl(
            "device", "pasteboard", "copy", "-j", "{out}", "--device", UDID,
            stdin_text="a\x00b")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls[-1], ["<stdin>", "a\x00b"])

    def test_copy_refuses_a_non_text_type(self):
        r, calls, _ = self.run_devicectl(
            "device", "pasteboard", "copy", "-j", "{out}", "--device", UDID,
            "--type", "public.png", stdin_text="x")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--type", r.stderr)

    def test_copy_refuses_more_than_one_file(self):
        r, calls, _ = self.run_devicectl(
            "device", "pasteboard", "copy", "-j", "{out}", "--device", UDID,
            "--file", "a.txt", "--file", "b.txt")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--file", r.stderr)

    def test_paste_writes_the_device_text_to_stdout(self):
        r, calls, doc = self.run_devicectl(
            "device", "pasteboard", "paste", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "paste", "--udid", UDID]])
        self.assertEqual(r.stdout, "device clipboard text")

    def test_paste_named_pasteboard_passes_through(self):
        r, calls, _ = self.run_devicectl(
            "device", "pasteboard", "paste", "-j", "{out}", "--device", UDID,
            "--device-pasteboard", "com.apple.find")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "paste", "--udid", UDID,
                                  "--pasteboard", "com.apple.find"]])

    def test_paste_refuses_json_stdout_like_apple(self):
        r, calls, _ = self.run_devicectl(
            "device", "pasteboard", "paste", "-j", "-", "--device", UDID,
            json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("json", r.stderr)
        # #266: a refused `-` must not leave a file literally named '-' behind
        self.assertNotIn("-", self.last_tmp_files)

    def test_paste_refuses_a_non_text_type_and_an_item_index(self):
        for extra in (["--type", "public.png"], ["--item", "2"]):
            r, calls, _ = self.run_devicectl(
                "device", "pasteboard", "paste", "-j", "{out}", "--device", UDID, *extra)
            self.assertNotEqual(r.returncode, 0, extra)
            self.assertEqual(calls, [], extra)


class DevicectlAppearance(Devicectl):
    def test_info_appearance_reports_the_current_style(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "appearance", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "user-interface-style",
                                  "--udid", UDID]])
        self.assertEqual(doc["result"], {"userInterfaceStyle": "dark"})
        self.assertIn("dark", r.stdout)

    def test_settings_appearance_mode_sets_the_style(self):
        r, calls, doc = self.run_devicectl(
            "device", "settings", "appearance", "-j", "{out}", "--device", UDID,
            "--mode", "dark")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "user-interface-style", "dark",
                                  "--udid", UDID]])
        self.assertEqual(doc["result"], {"appearance": {"userInterfaceStyle": "dark"}})

    def test_settings_appearance_accepts_the_short_mode(self):
        r, calls, _ = self.run_devicectl(
            "device", "settings", "appearance", "-j", "{out}", "--device", UDID,
            "--mode", "l")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "user-interface-style", "light",
                                  "--udid", UDID]])

    def test_settings_appearance_refuses_an_unknown_mode(self):
        r, calls, _ = self.run_devicectl(
            "device", "settings", "appearance", "-j", "{out}", "--device", UDID,
            "--mode", "sepia")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--mode", r.stderr)

    def test_settings_appearance_refuses_the_other_knobs(self):
        r, calls, _ = self.run_devicectl(
            "device", "settings", "appearance", "-j", "{out}", "--device", UDID,
            "--mode", "dark", "--text-size", "large", "--reduce-motion", "on")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--text-size", r.stderr)
        self.assertIn("--reduce-motion", r.stderr)

    def test_settings_appearance_needs_an_option(self):
        r, calls, _ = self.run_devicectl(
            "device", "settings", "appearance", "-j", "{out}", "--device", UDID)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--mode", r.stderr)


class DevicectlOrientation(Devicectl):
    def test_rotate_left_routes_to_the_orientation_feature(self):
        r, calls, doc = self.run_devicectl(
            "device", "orientation", "rotate", "left", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "rotate", "left",
                                  "--udid", UDID]])
        self.assertEqual(doc["result"]["orientation"]["currentDeviceOrientation"],
                         "landscapeLeft")

    def test_rotate_accepts_the_short_directions(self):
        r, calls, _ = self.run_devicectl(
            "device", "orientation", "rotate", "r", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "rotate", "right",
                                  "--udid", UDID]])

    def test_rotate_needs_a_direction(self):
        r, calls, _ = self.run_devicectl(
            "device", "orientation", "rotate", "-j", "{out}", "--device", UDID)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("direction", r.stderr)

    def test_rotate_refuses_an_unknown_direction(self):
        r, calls, _ = self.run_devicectl(
            "device", "orientation", "rotate", "spin", "-j", "{out}", "--device", UDID)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("direction", r.stderr)

    def test_orientation_get_reads_springboard(self):
        r, calls, doc = self.run_devicectl(
            "device", "orientation", "get", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["springboard", "orientation", "--udid", UDID]])
        self.assertEqual(doc["result"], {"deviceOrientation": 1})

    def test_orientation_set_stays_unrouted(self):
        r, calls, _ = self.run_devicectl(
            "device", "orientation", "set", "portrait", "-j", "{out}", "--device", UDID,
            json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("not routed on Linux", r.stderr)


class DevicectlInfoServices(Devicectl):
    def test_info_displays_passes_the_display_inventory_through(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "displays", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "get-display-info", "--udid", UDID]])
        self.assertEqual(doc["result"], {"displays": [{"uniqueId": "disp1",
                                                       "localizedName": "Built-in"}]})

    def test_info_auth_listing_passes_the_hardware_identifiers_through(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "authListing", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "get-auth-listing-identifiers",
                                  "--udid", UDID]])
        self.assertEqual(doc["result"], {"authListing": {"ECID": 123, "SerialNumber": "X1"}})

    def test_app_icon_fetches_to_the_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "icon.png")
            r, calls, doc = self.run_devicectl(
                "device", "info", "appIcon", "-j", "{out}", "--device", UDID,
                "--app-bundle-id", "com.example.app", "--destination", dest)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(calls, [["developer", "core-device", "fetch-app-icon",
                                      "com.example.app", dest, "--udid", UDID, "--no-placeholder"]])
            self.assertTrue(os.path.exists(dest))
            self.assertEqual(doc["result"], {"iconPath": dest})

    def test_app_icon_passes_dimensions_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "icon.png")
            r, calls, _ = self.run_devicectl(
                "device", "info", "appIcon", "-j", "{out}", "--device", UDID,
                "--app-bundle-id", "com.example.app", "--destination", dest,
                "--width", "100", "--height", "100", "--scale", "3")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(calls, [["developer", "core-device", "fetch-app-icon",
                                      "com.example.app", dest, "--udid", UDID,
                                      "--width", "100", "--height", "100", "--scale", "3",
                                      "--no-placeholder"]])

    def test_app_icon_allow_placeholder_true_drops_no_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "icon.png")
            r, calls, _ = self.run_devicectl(
                "device", "info", "appIcon", "-j", "{out}", "--device", UDID,
                "--app-bundle-id", "com.example.app", "--destination", dest,
                "--allow-placeholder", "true")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(calls, [["developer", "core-device", "fetch-app-icon",
                                      "com.example.app", dest, "--udid", UDID]])

    def test_app_icon_needs_a_bundle_id_and_a_destination(self):
        r, calls, _ = self.run_devicectl(
            "device", "info", "appIcon", "-j", "{out}", "--device", UDID)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--app-bundle-id", r.stderr)

        r, calls, _ = self.run_devicectl(
            "device", "info", "appIcon", "-j", "{out}", "--device", UDID,
            "--app-bundle-id", "com.example.app")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--destination", r.stderr)

    def test_app_icon_refuses_a_non_png_destination_and_missing_directory(self):
        r, calls, _ = self.run_devicectl(
            "device", "info", "appIcon", "-j", "{out}", "--device", UDID,
            "--app-bundle-id", "com.example.app", "--destination", "/tmp/icon.jpg")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn(".png", r.stderr)

        r, calls, _ = self.run_devicectl(
            "device", "info", "appIcon", "-j", "{out}", "--device", UDID,
            "--app-bundle-id", "com.example.app",
            "--destination", "/no/such/dir/icon.png")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("does not exist", r.stderr)

    def test_app_icon_refuses_app_path_and_bad_option_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "icon.png")
            for extra, needle in (
                    (["--app-path", "/x.app"], "--app-path"),
                    (["--allow-placeholder", "maybe"], "--allow-placeholder"),
                    (["--width", "huge"], "--width")):
                r, calls, _ = self.run_devicectl(
                    "device", "info", "appIcon", "-j", "{out}", "--device", UDID,
                    "--app-bundle-id", "com.example.app", "--destination", dest, *extra)
                self.assertNotEqual(r.returncode, 0, extra)
                self.assertEqual(calls, [], extra)
                self.assertIn(needle, r.stderr, extra)


class DevicectlSimulateLocation(Devicectl):
    def test_list_passes_the_scenarios_through(self):
        r, calls, doc = self.run_devicectl(
            "device", "simulate", "location", "list", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "location", "available-scenarios",
                                  "--udid", UDID]])
        self.assertEqual(doc["result"], {"locationScenarios":
                                         {"scenarios": [{"name": "freeway-drive"}]}})

    def test_coordinate_sets_a_fixed_location(self):
        r, calls, doc = self.run_devicectl(
            "device", "simulate", "location", "coordinate", "-j", "{out}", "--device", UDID,
            "--latitude", "37.7749", "--longitude", "-122.4194")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "simulate-location", "set", "--udid", UDID,
                                  "--", "37.7749", "-122.4194"]])
        self.assertEqual(doc["result"], {"location": {"latitude": 37.7749,
                                                      "longitude": -122.4194}})

    def test_coordinate_puts_negative_values_after_the_separator(self):
        # w71 CHANGES on #252: click reads a leading "-" as an option unless the
        # coordinates follow a "--" separator; options must come before it.
        r, calls, _ = self.run_devicectl(
            "device", "simulate", "location", "coordinate", "-j", "{out}", "--device", UDID,
            "--latitude", "-33.8688", "--longitude", "151.2093")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "simulate-location", "set", "--udid", UDID,
                                  "--", "-33.8688", "151.2093"]])

    def test_coordinate_needs_both_angles_and_numeric_ones(self):
        r, calls, _ = self.run_devicectl(
            "device", "simulate", "location", "coordinate", "-j", "{out}", "--device", UDID,
            "--latitude", "37.7749")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--longitude", r.stderr)

        r, calls, _ = self.run_devicectl(
            "device", "simulate", "location", "coordinate", "-j", "{out}", "--device", UDID,
            "--latitude", "north", "--longitude", "west")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--latitude", r.stderr)

    def test_clear_routes_to_the_simulate_location_service(self):
        r, calls, _ = self.run_devicectl(
            "device", "simulate", "location", "clear", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "simulate-location", "clear", "--udid", UDID]])

    def test_route_replays_a_densified_gpx_in_interval_mode(self):
        # 3.6 km of leg at 2 m/s with 300 s updates: one midpoint per leg plus the waypoints.
        r, calls, doc = self.run_devicectl(
            "device", "simulate", "location", "route", "-j", "{out}", "--device", UDID,
            "--mode", "interval", "--interval", "300", "--speed", "2",
            "--waypoints", "0.0,0.0", "0.01,0.0", "--waypoints", "0.01,0.02")
        self.assertEqual(r.returncode, 0, r.stderr)
        play = [c for c in calls if c[:3] == ["developer", "simulate-location", "play"]]
        self.assertEqual(len(play), 1)
        self.assertEqual(play[0][4], "0")
        gpx = next(c[1] for c in calls if c[0] == "<gpx>")
        pts = gpx.count("<trkpt")
        # 1111 m + 2219 m legs, 600 m steps -> 2 + 4 updates between, plus 3 waypoints.
        self.assertEqual(pts, doc["result"]["route"]["updates"])
        self.assertIn("0.000000", gpx)
        self.assertIn("<time>", gpx)
        # adjacent timestamps pace at the interval (or a waypoint remainder, never 0 dt
        # back-to-back beyond the seeded start point).
        import re as _re
        stamps = _re.findall(r"<time>([^<]+)</time>", gpx)
        self.assertEqual(len(stamps), pts)
        self.assertEqual(doc["result"]["route"]["mode"], "interval")
        self.assertEqual(doc["result"]["route"]["waypoints"], 3)

    def test_route_preserves_argv_interleaving_of_waypoints(self):
        r, calls, doc = self.run_devicectl(
            "device", "simulate", "location", "route", "-j", "{out}", "--device", UDID,
            "--mode", "distance", "--distance", "1000", "--speed", "10",
            "--waypoints", "0.0,0.0", "--waypoints", "0.0,0.02", "0.0,0.01")
        self.assertEqual(r.returncode, 0, r.stderr)
        gpx = next(c[1] for c in calls if c[0] == "<gpx>")
        self.assertLess(gpx.index('lon="0.010000"'), gpx.index('lon="0.020000"'))

    def test_route_waypoints_accepts_southern_latitude_comma_pairs(self):
        r, calls, _ = self.run_devicectl(
            "device", "simulate", "location", "route", "-j", "{out}", "--device", UDID,
            "--mode", "distance", "--distance", "100", "--speed", "10",
            "--waypoints", "-1,2", "--waypoints", "3,4")
        self.assertEqual(r.returncode, 0, r.stderr)
        gpx = next(c[1] for c in calls if c[0] == "<gpx>")
        self.assertIn('lat="-1.000000"', gpx)
        self.assertIn('lat="3.000000"', gpx)

    def test_route_short_arcs_across_the_date_line(self):
        r, calls, _ = self.run_devicectl(
            "device", "simulate", "location", "route", "-j", "{out}", "--device", UDID,
            "--mode", "distance", "--distance", "500", "--speed", "100",
            "--waypoints", "0.0,179.99", "0.0,-179.99")
        self.assertEqual(r.returncode, 0, r.stderr)
        import re as _re
        gpx = next(c[1] for c in calls if c[0] == "<gpx>")
        lons = [float(m.group(1)) for m in _re.finditer(r'lon="([^"]+)"', gpx)]
        self.assertGreater(len(lons), 2)
        self.assertTrue(any(abs(lon) >= 179.9 for lon in lons[1:-1]))

    def test_route_distance_mode_paces_by_distance_over_speed(self):
        r, calls, doc = self.run_devicectl(
            "device", "simulate", "location", "route", "-j", "{out}", "--device", UDID,
            "--mode", "distance", "--distance", "100", "--speed", "10",
            "--waypoints", "0.0,0.0", "0.0,0.004")
        self.assertEqual(r.returncode, 0, r.stderr)
        gpx = next(c[1] for c in calls if c[0] == "<gpx>")
        # ~444 m at 100 m steps: 4 midpoint updates + start + waypoint = 6 points, 10 s each.
        import re as _re
        stamps = _re.findall(r"<time>([^<]+)</time>", gpx)
        self.assertEqual(len(stamps), 6)
        import datetime as _dt
        epochs = [_dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() for s in stamps]
        secs = [round(e - epochs[0], 1) for e in epochs]
        # ~444 m at 100 m steps: 10 s per full step, the waypoint paid at its own remainder.
        self.assertEqual(secs[:5], [0.0, 10.0, 20.0, 30.0, 40.0])
        self.assertGreater(secs[-1], 40.0)
        self.assertLess(secs[-1], 50.0)

    def test_route_file_wins_over_other_route_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "route.json"
            cfg.write_text(json.dumps({"mode": "distance", "distance": 50, "speed": 5,
                                       "waypoints": [{"latitude": 1.0, "longitude": 2.0},
                                                     {"latitude": 1.001, "longitude": 2.0}]}))
            r, calls, doc = self.run_devicectl(
                "device", "simulate", "location", "route", "-j", "{out}", "--device", UDID,
                "--route-file", str(cfg), "--mode", "interval", "--interval", "1",
                "--speed", "99", "--waypoints", "9.9,9.9")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(doc["result"]["route"]["mode"], "distance")
        gpx = next(c[1] for c in calls if c[0] == "<gpx>")
        self.assertNotIn("9.900000", gpx)

    def test_route_needs_two_waypoints_mode_and_speed(self):
        for args, fragment in [
            (("--waypoints", "1.0,2.0"), "at least two"),
            (("--waypoints", "1.0,2.0", "3.0,4.0"), "--mode"),
            (("--waypoints", "1.0,2.0", "3.0,4.0", "--mode", "distance",
              "--distance", "100"), "--speed"),
            (("--waypoints", "1.0,2.0", "3.0,4.0", "--mode", "distance",
              "--speed", "10"), "--distance"),
            (("--waypoints", "bad", "3.0,4.0", "--mode", "distance",
              "--distance", "100", "--speed", "10"), "lat,lng"),
            (("--waypoints", "91.0,2.0", "3.0,4.0", "--mode", "distance",
              "--distance", "100", "--speed", "10"), "outside lat"),
        ]:
            r, calls, doc = self.run_devicectl(
                "device", "simulate", "location", "route", "-j", "{out}",
                "--device", UDID, *args)
            self.assertNotEqual(r.returncode, 0, (args, r.stdout))
            self.assertIn(fragment, r.stderr, args)
            self.assertFalse([c for c in calls if "simulate-location" in c[:2]], args)

    def test_route_rejects_a_bad_mode_and_nonpositive_numbers(self):
        for extra, fragment in [
            (("--mode", "teleport"), "distance or interval"),
            (("--mode", "distance", "--distance", "0", "--speed", "10"), "positive"),
            (("--mode", "interval", "--interval", "-1", "--speed", "10"), "positive"),
            (("--mode", "interval", "--interval", "5", "--speed", "nan"), "positive"),
        ]:
            r, calls, doc = self.run_devicectl(
                "device", "simulate", "location", "route", "-j", "{out}",
                "--device", UDID, "--waypoints", "1.0,2.0", "3.0,4.0", *extra)
            self.assertNotEqual(r.returncode, 0, (extra, r.stdout))
            self.assertIn(fragment, r.stderr, extra)

    def test_route_needs_a_device_and_rejects_bad_route_files(self):
        r, calls, doc = self.run_devicectl(
            "device", "simulate", "location", "route",
            "--waypoints", "1.0,2.0", "3.0,4.0", "--mode", "distance",
            "--distance", "100", "--speed", "10")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--device", r.stderr)
        r, calls, doc = self.run_devicectl(
            "device", "simulate", "location", "route", "--device", UDID,
            "--route-file", "/nonexistent/route.json")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot read --route-file", r.stderr)

    def test_scenario_stays_unrouted(self):
        # `route` now replays a synthesized GPX through the same DVT service (see the
        # route tests above); `scenario` alone still has no pmd3 setter — the service's
        # scenarios are read-only, so it keeps the honest refusal.
        r, calls, _ = self.run_devicectl(
            "device", "simulate", "location", "scenario", "-j", "{out}", "--device", UDID,
            json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("not routed on Linux", r.stderr)


class DevicectlManage(Devicectl):
    def test_pair_routes_to_lockdown_pair(self):
        r, calls, _ = self.run_devicectl(
            "manage", "pair", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["lockdown", "pair", "--udid", UDID]])
        self.assertIn("Paired", r.stdout)

    def test_unpair_routes_to_lockdown_unpair(self):
        r, calls, _ = self.run_devicectl(
            "manage", "unpair", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["lockdown", "unpair", "--udid", UDID]])
        self.assertIn("Unpaired", r.stdout)

    def test_manage_verbs_need_the_device_too(self):
        for verb in ("pair", "unpair"):
            r, calls, _ = self.run_devicectl("manage", verb, "-j", "{out}")
            self.assertNotEqual(r.returncode, 0, verb)
            self.assertEqual(calls, [], verb)
            self.assertIn("--device", r.stderr)


class DevicectlRename(Devicectl):
    def test_rename_sets_the_device_name(self):
        r, calls, _ = self.run_devicectl(
            "device", "rename", "--device", UDID, "--name", "Lab Phone", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["lockdown", "device-name", "Lab Phone", "--udid", UDID]])
        self.assertIn("Renamed to Lab Phone", r.stdout)

    def test_needs_one_name(self):
        for argv in ([], ["--name", "A", "--name", "B"]):
            r, calls, _ = self.run_devicectl(
                "device", "rename", "--device", UDID, *argv, json_output=False)
            self.assertNotEqual(r.returncode, 0, argv)
            self.assertEqual(calls, [], argv)
            self.assertIn("--name", r.stderr, argv)


class DevicectlFiltering(Devicectl):
    def test_search_filters_list_devices_across_all_fields(self):
        for flag in ("--search", "-s"):
            r, calls, doc = self.run_devicectl("list", "devices", "-j", "{out}", flag, "ipad")
            self.assertEqual(r.returncode, 0, flag + r.stderr)
            devices = doc["result"]["devices"]
            self.assertEqual([d["deviceProperties"]["name"] for d in devices], ["Studio iPad"], flag)

    def test_search_filters_info_processes(self):
        r, calls, doc = self.run_devicectl("device", "info", "processes", "-j", "{out}",
                                         "--device", UDID, "--search", "example")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p["name"] for p in doc["result"]["runningProcesses"]], ["Example"])

    def test_sort_by_orders_rows_by_a_key_path(self):
        r, calls, doc = self.run_devicectl("device", "info", "processes", "-j", "{out}",
                                         "--device", UDID, "--sort-by", "name")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p["name"] for p in doc["result"]["runningProcesses"]],
                         ["Example", "kernel_task", "SpringBoard"])

        r, calls, doc = self.run_devicectl("list", "devices", "-j", "{out}",
                                         "--sort-by", "deviceProperties.name")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([d["deviceProperties"]["name"] for d in doc["result"]["devices"]],
                         ["Josh's iPhone", "Studio iPad"])

    def test_sort_by_compares_numbers_as_numbers(self):
        # w71 CHANGES on #259: a text sort puts pid 10 before 9; numbers compare
        # as numbers and a missing key sorts last.
        procs = [{"pid": 9, "name": "nine", "isApplication": False},
                 {"pid": 100, "name": "hundred", "isApplication": False},
                 {"pid": 10, "name": "ten", "isApplication": False},
                 {"pid": 2, "name": "two", "isApplication": False},
                 {"name": "no-pid", "isApplication": False}]
        r, calls, doc = self.run_devicectl("device", "info", "processes", "-j", "{out}",
                                         "--device", UDID, "--sort-by", "processIdentifier",
                                         procs=procs)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p["name"] for p in doc["result"]["runningProcesses"]],
                         ["two", "nine", "ten", "hundred", "no-pid"])

    def test_sort_by_on_files_sorts_names(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID,
            "--domain-type", "systemCrashLogs", "--no-recurse", "--sort-by", "name")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(doc["result"], {"files": ["file.txt", "sub"]})

    def test_filter_and_column_flags_are_refused(self):
        for argv in (["--filter", "Name CONTAINS 'x'"], ["--columns", "name"],
                     ["--hide-default-columns"], ["--hide-headers"]):
            r, calls, _ = self.run_devicectl("list", "devices", "-j", "{out}", *argv)
            self.assertNotEqual(r.returncode, 0, argv)
            self.assertEqual(calls, [], argv)
            self.assertIn("not supported", r.stderr, argv)


class DevicectlLaunchOptions(Devicectl):
    def test_console_is_refused_before_any_service_call(self):
        for argv in (["--console"], ["--console", "-j", "-"]):
            r, calls, _ = self.run_devicectl("device", "process", "launch", "--device", UDID,
                                           *argv, "com.example.app", json_output=False)
            self.assertNotEqual(r.returncode, 0, argv)
            self.assertEqual(calls, [], argv)
            self.assertIn("--console has no service route", r.stderr, argv)

    def test_unrouted_launch_flags_are_refused(self):
        for argv in (["-u", "mobile"], ["--working-directory", "/tmp"],
                     ["--arch", "arm64"], ["--payload-url", "file:///x"],
                     ["--display", "disp1"], ["--launch-persistent-identifier", "id1"],
                     ["--no-activate"]):
            r, calls, _ = self.run_devicectl("device", "process", "launch", "--device", UDID,
                                           *argv, "com.example.app")
            self.assertNotEqual(r.returncode, 0, argv)
            self.assertEqual(calls, [], argv)
            self.assertIn("no service route", r.stderr, argv)


class DevicectlTransferOptions(Devicectl):
    def test_copy_refuses_user_and_remove_existing_content(self):
        for argv in (["-u", "mobile"], ["--user", "mobile"],
                     ["--remove-existing-content", "true"]):
            r, calls, _ = self.run_devicectl(
                "device", "copy", "to", "--device", UDID, "--source", "/tmp/x",
                "--domain-type", "appDataContainer", "--domain-identifier", "com.example.app",
                *argv)
            self.assertNotEqual(r.returncode, 0, argv)
            self.assertEqual(calls, [], argv)
            self.assertIn("no service route", r.stderr, argv)

    def test_a_bare_remove_existing_content_is_refused_too(self):
        # wB4 CHANGES on #261: Apple declares the flag boolean, so a bare
        # --remove-existing-content is the true form and must be refused.
        r, calls, _ = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--source", "/tmp/x",
            "--domain-type", "appDataContainer", "--domain-identifier", "com.example.app",
            "--remove-existing-content")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        # Refused either way: the boolean-flag fix calls it "no service route"; where
        # the valued-option value check also exists (the global-surface PR) it errors first.
        self.assertRegex(r.stderr, "no service route|needs a value")

    def test_remove_existing_content_false_is_apples_default(self):
        r, calls, _ = self.run_devicectl(
            "device", "copy", "to", "--device", UDID, "--source", "/tmp/x",
            "--domain-type", "appDataContainer", "--domain-identifier", "com.example.app",
            "--remove-existing-content", "false")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls[0][:3], ["apps", "push", "com.example.app"])

    def test_info_files_refuses_username(self):
        r, calls, _ = self.run_devicectl(
            "device", "info", "files", "--device", UDID,
            "--domain-type", "systemCrashLogs", "--username", "mobile")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--username", r.stderr)


class DevicectlLogOutput(Devicectl):
    def test_log_output_captures_the_human_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = str(Path(tmp) / "run.log")
            r, calls, _ = self.run_devicectl("list", "devices", "-l", log)
            self.assertEqual(r.returncode, 0, r.stderr)
            text = Path(log).read_text()
            self.assertIn("Josh's iPhone", text)
            self.assertIn("Studio iPad", text)

    def test_log_output_captures_the_error_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = str(Path(tmp) / "run.log")
            os.environ["FAKE_PMD3_FAIL"] = "1"
            try:
                r, calls, _ = self.run_devicectl("device", "info", "lockState",
                                               "--device", UDID, "-l", log)
            finally:
                del os.environ["FAKE_PMD3_FAIL"]
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("ERROR:", Path(log).read_text())

    def test_an_unwritable_log_output_fails_with_a_named_error(self):
        r, calls, _ = self.run_devicectl("list", "devices", "-l", "/nonexistent-dir-x/run.log")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--log-output", r.stderr)

    def test_a_validation_error_reaches_the_log(self):
        # wB4 CHANGES on #260: devicectl_problem ran before the log opened, so
        # a validation error returned with no log file at all.
        with tempfile.TemporaryDirectory() as tmp:
            log = str(Path(tmp) / "run.log")
            r, calls, _ = self.run_devicectl("device", "info", "apps", "-l", log)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("--device", Path(log).read_text())

    def test_log_output_with_dash_j_on_stdout_captures_the_human_output(self):
        # The -j - swap nests inside the tee: human output goes to stderr and the log.
        with tempfile.TemporaryDirectory() as tmp:
            log = str(Path(tmp) / "run.log")
            r, calls, _ = self.run_devicectl("device", "info", "lockState", "--device", UDID,
                                           "-l", log, "-j", "-", json_output=False)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout[r.stdout.find("{"):])["info"]["outcome"],
                             "success")
            self.assertIn("unlocked", r.stderr)
            self.assertIn("unlocked", Path(log).read_text())


class DevicectlJsonStdout(Devicectl):
    def test_dash_j_writes_the_doc_to_stdout_and_moves_human_output(self):
        r, calls, _ = self.run_devicectl("device", "info", "lockState", "--device", UDID,
                                       "-j", "-", json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads(r.stdout[r.stdout.find("{"):])
        self.assertEqual(doc["info"]["outcome"], "success")
        self.assertIn("lockState", doc["result"])
        self.assertIn("unlocked", r.stderr)  # the human-readable line moved off stdout

    def test_dev_stdout_and_dev_fd1_also_select_stdout(self):
        for sel in ("/dev/stdout", "/dev/fd/1"):
            r, calls, _ = self.run_devicectl("device", "info", "lockState", "--device", UDID,
                                           "-j", sel, json_output=False)
            self.assertEqual(r.returncode, 0, sel + r.stderr)
            self.assertEqual(json.loads(r.stdout[r.stdout.find("{"):])["info"]["outcome"],
                             "success", sel)

    def test_no_literal_dash_file_is_written(self):
        self.run_devicectl("device", "info", "lockState", "--device", UDID, "-j", "-",
                           json_output=False)
        self.assertFalse(os.path.exists("-"))

    def test_an_error_still_writes_the_doc_to_stdout(self):
        r, calls, _ = self.run_devicectl("device", "info", "lockState", "-j", "-",
                                       json_output=False)
        self.assertNotEqual(r.returncode, 0)
        doc = json.loads(r.stdout[r.stdout.find("{"):])
        self.assertEqual(doc["info"]["outcome"], "failed")
        self.assertIn("--device", r.stderr)

    def test_paste_still_refuses_stdout_json(self):
        for sel in ("-", "/dev/stdout"):
            r, calls, _ = self.run_devicectl("device", "pasteboard", "paste", "--device", UDID,
                                             "-j", sel, json_output=False)
            self.assertNotEqual(r.returncode, 0, sel)
            self.assertEqual(calls, [], sel)
            self.assertIn("--json-output", r.stderr, sel)


@unittest.skipUnless(shutil.which("openssl"), "needs openssl")
class DevicectlProfileValidate(Devicectl):
    def _profiles(self, tmp):
        """Fixtures: a real CMS-signed .mobileprovision pair (openssl), plus unsigned .mobileconfig
        files — one complete, one missing required keys."""
        d = Path(tmp)
        cert, key = d / "cert.pem", d / "key.pem"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-keyout", str(key),
                        "-out", str(cert), "-days", "2", "-nodes", "-subj", "/CN=w98-test"],
                       check=True, capture_output=True)
        base = d / "base.plist"
        prov = {"AppIDName": "Test App", "Entitlements": {}, "Name": "Test Prov",
                "TeamIdentifier": "TEAM123456", "UUID": "E30CB2E6-7F58-4A84-9F2F-000000000000"}
        for name, expires in (("valid", datetime.datetime.now() + datetime.timedelta(days=30)),
                              ("expired", datetime.datetime(2020, 1, 1))):
            with open(base, "wb") as f:
                plistlib.dump({**prov, "ExpirationDate": expires}, f)
            subprocess.run(["openssl", "smime", "-sign", "-binary", "-nodetach", "-in", str(base),
                            "-signer", str(cert), "-inkey", str(key), "-outform", "DER",
                            "-out", str(d / f"{name}.mobileprovision")],
                           check=True, capture_output=True)
        conf = {"PayloadType": "Configuration", "PayloadVersion": 1,
                "PayloadIdentifier": "com.example.profile", "PayloadUUID": "uuid",
                "PayloadContent": [{"PayloadType": "com.apple.wifi.managed"}]}
        with open(d / "valid.mobileconfig", "wb") as f:
            plistlib.dump(conf, f)
        with open(d / "thin.mobileconfig", "wb") as f:
            plistlib.dump({"PayloadType": "Configuration"}, f)
        # XML that is not well-formed (a mismatched tag): plistlib.loads raises
        # xml.parsers.expat.ExpatError, not InvalidFileException, on both parse paths.
        broken = b'<?xml version="1.0"?><plist><dict><key>A</key></dict></plist>'
        (d / "broken.mobileconfig").write_bytes(broken)
        (d / "base.plist").write_bytes(broken)
        subprocess.run(["openssl", "smime", "-sign", "-binary", "-nodetach", "-in", str(base),
                        "-signer", str(cert), "-inkey", str(key), "-outform", "DER",
                        "-out", str(d / "broken.mobileprovision")],
                       check=True, capture_output=True)
        return d

    def test_valid_profiles_validate_without_a_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self._profiles(tmp)
            r, calls, doc = self.run_devicectl(
                "device", "profile", "validate", "-j", "{out}",
                str(d / "valid.mobileprovision"), str(d / "valid.mobileconfig"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(calls, [])
            self.assertEqual(doc["result"], {"validatedProfiles": [
                {"path": str(d / "valid.mobileprovision"), "type": "provisioning", "valid": True},
                {"path": str(d / "valid.mobileconfig"), "type": "configuration", "valid": True}]})
            self.assertIn("VALID", r.stdout)

    def test_expired_or_malformed_profiles_fail_and_name_the_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self._profiles(tmp)
            r, calls, _ = self.run_devicectl(
                "device", "profile", "validate", "-j", "{out}",
                str(d / "expired.mobileprovision"), str(d / "thin.mobileconfig"))
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(calls, [])
            self.assertIn("expired", r.stdout)
            self.assertIn("missing required keys", r.stdout)
            self.assertIn("expired.mobileprovision", r.stderr)

    def test_malformed_xml_is_invalid_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self._profiles(tmp)
            for path in (d / "broken.mobileconfig", d / "broken.mobileprovision"):
                r, calls, _ = self.run_devicectl(
                    "device", "profile", "validate", "-j", "{out}", str(path))
                self.assertNotEqual(r.returncode, 0, path.name)
                self.assertNotIn("Traceback", r.stderr, path.name)
                self.assertNotIn("ExpatError", r.stderr, path.name)
                self.assertIn("INVALID", r.stdout, path.name)
                self.assertIn("no readable plist payload", r.stdout, path.name)

    def test_one_corrupt_file_does_not_abort_the_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self._profiles(tmp)
            r, calls, doc = self.run_devicectl(
                "device", "profile", "validate", "-j", "{out}",
                str(d / "broken.mobileconfig"), str(d / "valid.mobileconfig"))
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(f"INVALID configuration {d / 'broken.mobileconfig'}", r.stdout)
            self.assertIn(f"VALID   configuration {d / 'valid.mobileconfig'}", r.stdout)
            self.assertIn("broken.mobileconfig", r.stderr)
            self.assertNotIn("valid.mobileconfig", r.stderr)

    def test_needs_a_path_a_real_file_and_a_known_type(self):
        r, calls, _ = self.run_devicectl("device", "profile", "validate", "-j", "{out}")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("at least one profile path", r.stderr)

        r, calls, _ = self.run_devicectl("device", "profile", "validate", "-j", "{out}",
                                       "/nonexistent.mobileprovision")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no such profile file", r.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            odd = Path(tmp) / "profile.bin"
            odd.write_bytes(b"x")
            r, _, _ = self.run_devicectl("device", "profile", "validate", "-j", "{out}", str(odd))
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("cannot tell the type", r.stderr)

    def test_type_flag_forces_the_interpretation(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = self._profiles(tmp)
            odd = d / "forced.bin"
            odd.write_bytes((d / "valid.mobileconfig").read_bytes())
            r, calls, doc = self.run_devicectl(
                "device", "profile", "validate", "-j", "{out}", "--type", "configuration", str(odd))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(doc["result"]["validatedProfiles"][0]["type"], "configuration")


class DevicectlInfoFiles(Devicectl):
    def test_lists_the_domain_root_recursively_by_default(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID,
            "--domain-type", "systemCrashLogs")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [
            ["developer", "core-device", "list-directory", "systemCrashLogs", ".", "--udid", UDID],
            ["developer", "core-device", "stat", "systemCrashLogs", "sub", "--udid", UDID,
             "--no-follow-symlinks"],
            ["developer", "core-device", "list-directory", "systemCrashLogs", "sub", "--udid", UDID],
            ["developer", "core-device", "stat", "systemCrashLogs", "sub/inner.log",
             "--udid", UDID, "--no-follow-symlinks"],
            ["developer", "core-device", "stat", "systemCrashLogs", "sub/up.lnk",
             "--udid", UDID, "--no-follow-symlinks"],
            ["developer", "core-device", "stat", "systemCrashLogs", "file.txt", "--udid", UDID,
             "--no-follow-symlinks"]])
        self.assertEqual(doc["result"], {"files": ["sub", "sub/inner.log", "sub/up.lnk", "file.txt"]})

    def test_a_symlinked_directory_is_listed_but_never_walked(self):
        # Without --no-follow-symlinks the fake's stat reports up.lnk as a directory whose
        # listing is itself — an unbounded recursion. With the flag it is a link: listed once.
        r, calls, doc = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID,
            "--domain-type", "systemCrashLogs")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sub/up.lnk", doc["result"]["files"])
        self.assertNotIn("up.lnk", [c[4] for c in calls
                                    if c[:3] == ["developer", "core-device", "list-directory"]])

    def test_a_self_listing_directory_terminates(self):
        # every directory under "cycle" lists a same-named child: only the depth cap stops it
        r, calls, doc = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID,
            "--domain-type", "systemCrashLogs", "--subdirectory", "cycle")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(doc["result"]["files"]), 64)
        self.assertEqual(len([c for c in calls
                              if c[:3] == ["developer", "core-device", "list-directory"]]), 64)

    def test_no_recurse_lists_the_root_flat(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID,
            "--domain-type", "systemCrashLogs", "--no-recurse")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "list-directory", "systemCrashLogs",
                                  ".", "--udid", UDID]])
        self.assertEqual(doc["result"], {"files": ["sub", "file.txt"]})

    def test_subdirectory_starts_the_walk_below_the_root(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID,
            "--domain-type", "systemCrashLogs", "--subdirectory", "sub", "--no-recurse")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "list-directory", "systemCrashLogs",
                                  "sub", "--udid", UDID]])
        self.assertEqual(doc["result"], {"files": ["sub/inner.log", "sub/up.lnk"]})

    def test_search_filters_names_case_insensitively(self):
        for flag in ("--search", "-s"):
            r, calls, doc = self.run_devicectl(
                "device", "info", "files", "-j", "{out}", "--device", UDID,
                "--domain-type", "systemCrashLogs", "--no-recurse", flag, "FILE")
            self.assertEqual(r.returncode, 0, flag + r.stderr)
            self.assertEqual(doc["result"], {"files": ["file.txt"]}, flag)

    def test_needs_a_domain_type_and_a_valid_one(self):
        r, calls, _ = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--domain-type", r.stderr)

        r, calls, _ = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID,
            "--domain-type", "mobileData")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("not a file domain", r.stderr)

    def test_container_domains_need_the_identifier(self):
        r, calls, _ = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID,
            "--domain-type", "appDataContainer")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--domain-identifier", r.stderr)

        r, calls, _ = self.run_devicectl(
            "device", "info", "files", "-j", "{out}", "--device", UDID,
            "--domain-type", "appDataContainer", "--domain-identifier", "com.example.app",
            "--no-recurse")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "list-directory",
                                  "appDataContainer", ".", "--udid", UDID,
                                  "--identifier", "com.example.app"]])


class DevicectlPairingsAndReset(Devicectl):
    def test_pairings_list_prints_and_returns_rows(self):
        r, calls, doc = self.run_devicectl(
            "device", "pairings", "list", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["companion", "list", "--udid", UDID]])
        self.assertIn("Joshua's Watch", r.stdout)
        self.assertIn("watch-udid-1", r.stdout)
        self.assertEqual(len(doc["result"]["pairedDevices"]), 2)

    def test_pairings_list_search_and_sort(self):
        r, _, doc = self.run_devicectl(
            "device", "pairings", "list", "-j", "{out}", "--device", UDID,
            "--search", "watch")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([d["DeviceName"] for d in doc["result"]["pairedDevices"]],
                         ["Joshua's Watch"])
        r, _, doc = self.run_devicectl(
            "device", "pairings", "list", "-j", "{out}", "--device", UDID,
            "--sort-by", "DeviceName")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([d["DeviceName"] for d in doc["result"]["pairedDevices"]],
                         ["Beats Fit", "Joshua's Watch"])

    def test_pairings_list_refuses_nspredicate(self):
        r, calls, _ = self.run_devicectl(
            "device", "pairings", "list", "--device", UDID,
            "--filter", "Name CONTAINS 'x'")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("not supported", r.stderr)

    def test_settings_reset_routes_to_erase_device(self):
        r, calls, _ = self.run_devicectl(
            "device", "settings", "reset", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["profile", "erase-device", "--udid", UDID]])
        self.assertIn("reset", r.stdout.lower())

    def test_settings_reset_refuses_dry_run_and_extra_operands(self):
        r, calls, _ = self.run_devicectl(
            "device", "settings", "reset", "--device", UDID, "--dry-run")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("--dry-run", r.stderr)

        # --dry-run must not be swallowed as --json-output's filename (P0 safety).
        r, calls, _ = self.run_devicectl(
            "device", "settings", "reset", "--device", UDID,
            "--json-output", "--dry-run", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("needs a value", r.stderr)

        r, calls, _ = self.run_devicectl(
            "device", "settings", "reset", "--device", UDID,
            "--json-output", "-h", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("needs a value", r.stderr)

        r, calls, _ = self.run_devicectl(
            "device", "settings", "reset", "--device", UDID, "oops")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("no positional", r.stderr)

    def test_ddi_services_auto_mounts_then_reads_rsd(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "ddiServices", "-j", "{out}", "--device", UDID)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["mounter", "auto-mount", "--udid", UDID],
                                 ["remote", "rsd-info", "--udid", UDID]])
        self.assertIn("com.apple.dt.deviceinfo", r.stdout)
        self.assertIn("com.apple.instruments.remoteserver",
                      doc["result"]["ddiServices"])

    def test_ddi_services_no_auto_mount_skips_the_mount(self):
        r, calls, doc = self.run_devicectl(
            "device", "info", "ddiServices", "-j", "{out}", "--device", UDID,
            "--no-auto-mount-ddis")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["remote", "rsd-info", "--udid", UDID]])

    def test_device_name_resolves_through_usbmux(self):
        r, calls, _ = self.run_devicectl(
            "device", "info", "lockState", "--device", "Josh's iPhone",
            json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["usbmux", "list"],
                                 ["developer", "core-device", "get-lockstate",
                                  "--udid", UDID]])

    def test_device_serial_and_ecid_resolve(self):
        for want in ("F2LXPHONE1", "700001", "aae61"):  # serial, decimal ecid, hex ecid
            r, calls, _ = self.run_devicectl(
                "device", "reboot", "--device", want, json_output=False)
            self.assertEqual(r.returncode, 0, want + r.stderr)
            self.assertEqual(calls[0], ["usbmux", "list"], want)
            self.assertEqual(calls[1][:2], ["diagnostics", "restart"], want)
            self.assertIn(UDID, calls[1], want)

    def test_device_udid_passes_without_a_lookup(self):
        r, calls, _ = self.run_devicectl(
            "device", "info", "lockState", "--device", UDID, json_output=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(calls, [["developer", "core-device", "get-lockstate",
                                  "--udid", UDID]])

    def test_unmatched_device_name_fails_before_the_service(self):
        r, calls, _ = self.run_devicectl(
            "device", "reboot", "--device", "Nobody's Phone", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [["usbmux", "list"]])
        self.assertIn("no connected device matches", r.stderr)


class DevicectlGlobalSurface(Devicectl):
    """devicectl's own top-level surface: --version, bare/--help, and the global -t deadline."""

    def test_version_prints_the_shim_version(self):
        r = subprocess.run([str(XCRUN), "devicectl", "--version"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("devicectl", r.stdout)
        self.assertIn("pymobiledevice3", r.stdout)

    def test_help_lists_the_routed_verbs(self):
        for argv in (["devicectl"], ["devicectl", "--help"], ["devicectl", "-h"]):
            r = subprocess.run([str(XCRUN), *argv], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, argv)
            self.assertIn("devicectl list devices", r.stdout)
            self.assertIn("devicectl device reboot", r.stdout)

    def test_verb_help_prints_the_handler_doc(self):
        r = subprocess.run([str(XCRUN), "devicectl", "device", "reboot", "--help"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertIn("USAGE: devicectl device reboot", r.stdout)

    def test_timeout_is_an_overall_deadline(self):
        # -t 0 is already out of budget before the first service call.
        r, calls, doc = self.run_devicectl(
            "list", "devices", "-j", "{out}", "-t", "0", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(calls, [])
        self.assertIn("timed out", r.stderr)

    def test_a_call_outlasting_the_budget_fails_the_command(self):
        # The fake prints a parseable partial answer for "install", then hangs: the call
        # is killed at the -t deadline and the command must fail, not exit 0 on that output.
        r, calls, doc = self.run_devicectl(
            "device", "install", "app", "/tmp/x.app", "--device", UDID, "-t", "0.4",
            sleep=10, sleep_match="install", json_output=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("timed out", r.stderr)
        self.assertEqual(doc["info"]["outcome"], "failed")

    def test_timeout_needs_a_number(self):
        r, calls, _ = self.run_devicectl(
            "list", "devices", "-t", "later", json_output=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("numeric", r.stderr)

    def test_a_valued_option_with_no_value_is_an_error(self):
        for argv in (("device", "reboot", "--device"),
                     ("list", "devices", "-j"),
                     ("device", "info", "apps", "--device", UDID, "--sort-by"),
                     ("device", "settings", "reset", "--device", UDID, "--json-output", "--dry-run"),
                     ("device", "settings", "reset", "--device", UDID, "--json-output", "-h")):
            r = subprocess.run([str(XCRUN), "devicectl", *argv],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0, argv)
            self.assertIn("needs a value", r.stderr, argv)


class DevicectlManageDdis(Devicectl):
    """`manage ddis clean` / `update` are local host operations (no --device). Bare `manage ddis`
    stays unrouted."""

    def _run(self, tmp, *args):
        env = {k: v for k, v in os.environ.items() if k != "XDG_DATA_HOME"}
        env["HOME"] = str(tmp)
        env.pop("PYMOBILEDEVICE3", None)
        return subprocess.run([str(XCRUN), "devicectl", *args],
                              capture_output=True, text=True, env=env)

    def test_clean_removes_both_cache_stores(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ddi = home / ".local/share/pymobiledevice3/Xcode_iOS_DDI_Personalized"
            xcode = home / ".local/share/pymobiledevice3/Xcode.app/Content"
            ddi.mkdir(parents=True)
            xcode.mkdir(parents=True)
            (ddi / "Image.dmg").write_bytes(b"x")
            out = home / "out.json"
            env = {**os.environ, "HOME": str(tmp)}
            env.pop("XDG_DATA_HOME", None)
            env.pop("PYMOBILEDEVICE3", None)
            r = subprocess.run([str(XCRUN), "devicectl", "manage", "ddis", "clean",
                                "--json-output", str(out)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(ddi.exists())
            self.assertFalse((home / ".local/share/pymobiledevice3/Xcode.app").exists())
            doc = json.loads(out.read_text())
            self.assertEqual(doc["info"]["outcome"], "success")
            self.assertEqual(len(doc["result"]["removed"]), 2)
            self.assertIn("Removed cached DDI store", r.stdout)

    def test_clean_with_nothing_cached_is_honest(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._run(Path(tmp), "manage", "ddis", "clean")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("No downloaded DDIs cached.", r.stdout)

    def test_clean_unlinks_a_symlinked_store_without_touching_the_target(self):
        # A symlinked Xcode.app (real image kept on another volume) must lose only the link:
        # shutil.rmtree on a link raises OSError and would have half-purged the cache.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            real = home / "elsewhere/Xcode.app"
            real.mkdir(parents=True)
            (real / "Image.dmg").write_bytes(b"x")
            cache = home / ".local/share/pymobiledevice3"
            (cache / "Xcode_iOS_DDI_Personalized").mkdir(parents=True)
            os.symlink(str(real), cache / "Xcode.app")
            r = self._run(home, "manage", "ddis", "clean")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse((cache / "Xcode.app").exists())
            self.assertFalse((cache / "Xcode_iOS_DDI_Personalized").exists())
            self.assertTrue((real / "Image.dmg").exists())  # the target survives
            self.assertIn("Removed cached DDI link", r.stdout)

    def test_legacy_pymobiledevice3_dir_wins_over_xdg(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            legacy = home / ".pymobiledevice3/Xcode_iOS_DDI_Personalized"
            legacy.mkdir(parents=True)
            xdg_ddi = home / ".local/share/pymobiledevice3/Xcode_iOS_DDI_Personalized"
            xdg_ddi.mkdir(parents=True)
            r = self._run(Path(tmp), "manage", "ddis", "clean")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(legacy.exists())   # legacy dir is the cache pmd3 uses
            self.assertTrue(xdg_ddi.exists())   # XDG copy untouched: pmd3 would not see it

    def test_update_refreshes_the_personalized_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if k != "XDG_DATA_HOME"}
            env["HOME"] = tmp
            pmd3 = Path(tmp) / "pymobiledevice3"
            pmd3.write_text(FAKE)
            pmd3.chmod(0o755)
            env["PYMOBILEDEVICE3"] = str(pmd3)
            env["FAKE_PMD3_LOG"] = str(Path(tmp) / "log")
            env["FAKE_DDI_BUILD"] = "23B100"
            env["FAKE_DDI_IOS"] = "27.3"
            r = subprocess.run([str(XCRUN), "devicectl", "manage", "ddis", "update",
                                "--json-output", str(Path(tmp) / "out.json")],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            doc = json.loads((Path(tmp) / "out.json").read_text())
            self.assertEqual(doc["result"]["ddi"]["productBuildVersion"], "23B100")
            manifest = (Path(tmp) / ".local/share/pymobiledevice3"
                        / "Xcode_iOS_DDI_Personalized/BuildManifest.plist")
            self.assertTrue(manifest.is_file())

    def test_update_rejects_operands(self):
        with tempfile.TemporaryDirectory() as tmp:
            pmd3 = Path(tmp) / "pymobiledevice3"
            pmd3.write_text(FAKE)
            pmd3.chmod(0o755)
            env = {**os.environ, "HOME": tmp, "PYMOBILEDEVICE3": str(pmd3),
                   "FAKE_PMD3_LOG": str(Path(tmp) / "log")}
            r = subprocess.run([str(XCRUN), "devicectl", "manage", "ddis", "update", "iOS"],
                               capture_output=True, text=True, env=env)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("takes no operands", r.stderr)

    def test_pmd3_python_reads_env_shebang(self):
        """Real pmd3 launchers use #!/usr/bin/env python3; DDI update must not run /usr/bin/env -c."""
        from importlib.machinery import SourceFileLoader

        mod = SourceFileLoader("xcrun_linux", str(XCRUN)).load_module()
        with tempfile.TemporaryDirectory() as tmp:
            pmd3 = Path(tmp) / "pymobiledevice3"
            pmd3.write_text("#!/usr/bin/env python3\n")
            self.assertEqual(mod._pmd3_python(str(pmd3)), "python3")

    def test_manage_ddis_bare_stays_unrouted(self):
        r = subprocess.run([str(XCRUN), "devicectl", "manage", "ddis"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not routed", r.stderr)

    def test_help_omits_the_device_flag(self):
        r = subprocess.run([str(XCRUN), "devicectl", "manage", "ddis", "clean", "--help"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("--device", r.stdout)

    def test_preferred_ddi_reports_the_cached_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ddi = home / ".local/share/pymobiledevice3/Xcode_iOS_DDI_Personalized"
            ddi.mkdir(parents=True)
            with open(ddi / "BuildManifest.plist", "wb") as f:
                plistlib.dump({"ProductBuildVersion": "23A999",
                               "ProductVersion": "27.2"}, f)
            out = home / "out.json"
            env = {**os.environ, "HOME": str(tmp)}
            env.pop("XDG_DATA_HOME", None)
            env.pop("PYMOBILEDEVICE3", None)
            r = subprocess.run([str(XCRUN), "devicectl", "list", "preferredDDI",
                                "--json-output", str(out)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            doc = json.loads(out.read_text())
            platforms = doc["result"]["platforms"]
            # Apple's shape: every platform key present, only iOS populated on Linux.
            self.assertEqual(sorted(platforms), ["iOS", "macOS", "tvOS", "watchOS", "xrOS"])
            self.assertIn("hostCoreDeviceVersion", doc["result"])
            self.assertEqual(len(platforms["iOS"]), 1)
            entry = platforms["iOS"][0]
            meta = entry["ddiMetadata"]
            self.assertEqual(meta["platform"], "iOS")
            self.assertEqual(meta["variant"], "personalized")
            self.assertTrue(entry["hostDDI"].startswith("file://"))
            self.assertTrue(entry["hostDDI"].endswith("Xcode_iOS_DDI_Personalized"))
            # Fields only a real CoreDevice can answer emit null, not a plausible
            # value — developmentRevision included (#270 review).
            for key in ("buildUpdate", "contentIsCompatible",
                        "coreDeviceVersionChecksIncludeDevelopmentRevision",
                        "developmentRevision", "enforcingCoreDeviceVersionChecks",
                        "isUsable"):
                self.assertIsNone(meta[key], key)
            # Human output prints the plain cache path, not the file:// URL.
            self.assertIn(str(ddi), r.stdout)
            self.assertNotIn("file://", r.stdout)
            versions = {p["name"]: p["version"] for p in meta["projectMetadata"]}
            self.assertEqual(versions["ProductBuildVersion"], "23A999")
            self.assertEqual(versions["ProductVersion"], "27.2")
            self.assertIn("23A999", r.stdout)

    def test_preferred_ddi_with_empty_cache_is_honest(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._run(Path(tmp), "list", "preferredDDI")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("No downloaded DDI is cached", r.stdout)

    def test_preferred_ddi_accepts_apples_xros_and_macos_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            for platform in ("xrOS", "macOS"):
                r = self._run(Path(tmp), "list", "preferredDDI",
                              "--platform", platform)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("No downloaded DDI is cached", r.stdout)

    def test_preferred_ddi_empty_cache_emits_all_platform_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.json"
            env = {**os.environ, "HOME": str(tmp)}
            env.pop("XDG_DATA_HOME", None)
            env.pop("PYMOBILEDEVICE3", None)
            r = subprocess.run([str(XCRUN), "devicectl", "list", "preferredDDI",
                                "--json-output", str(out)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            doc = json.loads(out.read_text())
            self.assertEqual(sorted(doc["result"]["platforms"]),
                             ["iOS", "macOS", "tvOS", "watchOS", "xrOS"])
            self.assertFalse(any(doc["result"]["platforms"].values()))

    def test_preferred_ddi_percent_encodes_a_space_in_the_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home dir"
            ddi = home / ".local/share/pymobiledevice3/Xcode_iOS_DDI_Personalized"
            ddi.mkdir(parents=True)
            with open(ddi / "BuildManifest.plist", "wb") as f:
                plistlib.dump({"ProductBuildVersion": "23A999"}, f)
            out = home / "out.json"
            env = {**os.environ, "HOME": str(home)}
            env.pop("XDG_DATA_HOME", None)
            env.pop("PYMOBILEDEVICE3", None)
            r = subprocess.run([str(XCRUN), "devicectl", "list", "preferredDDI",
                                "--json-output", str(out)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            entry = json.loads(out.read_text())["result"]["platforms"]["iOS"][0]
            self.assertIn("%20", entry["hostDDI"])
            self.assertNotIn(" ", entry["hostDDI"])

    def test_preferred_ddi_watchos_does_not_report_the_ios_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ddi = home / ".local/share/pymobiledevice3/Xcode_iOS_DDI_Personalized"
            ddi.mkdir(parents=True)
            with open(ddi / "BuildManifest.plist", "wb") as f:
                plistlib.dump({"ProductBuildVersion": "23A999",
                               "ProductVersion": "27.2"}, f)
            out = home / "out.json"
            env = {**os.environ, "HOME": str(tmp)}
            env.pop("XDG_DATA_HOME", None)
            env.pop("PYMOBILEDEVICE3", None)
            r = subprocess.run([str(XCRUN), "devicectl", "list", "preferredDDI",
                                "--platform", "watchOS", "--json-output", str(out)],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            doc = json.loads(out.read_text())
            # --platform filters which list is populated; all Apple keys stay present.
            self.assertEqual(doc["result"]["platforms"]["watchOS"], [])
            self.assertEqual(doc["result"]["platforms"]["iOS"], [])
            self.assertIn("No downloaded DDI is cached", r.stdout)
            self.assertNotIn("23A999", r.stdout)


if __name__ == "__main__":
    unittest.main()
