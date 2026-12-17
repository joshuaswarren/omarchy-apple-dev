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
                         [("phone1", "device-a64-ph1",
                           "com.apple.CoreSimulator.SimDeviceType.iPhone-17"),
                          ("iPhone 17 Pro", "device-a64-ph2",
                           "com.apple.CoreSimulator.SimDeviceType.iPhone-17-Pro")])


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
            r = subprocess.run([str(XCRUN), "simctl", "darwinup", "device-a64-ph1"],
                               capture_output=True, text=True,
                               env={**os.environ, "X86SIM": str(x86sim)})
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("not routed", r.stderr)


class SimctlLogVerbs(unittest.TestCase):
    """spawn and logverbose route to x86sim: `simctl spawn booted log stream`
    is the simulator's unified-log path CI drivers capture, and logverbose
    toggles it before the stream starts."""

    def run_simctl(self, *args, x86sim_body="", want_log=True, check=True):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text(f"#!/bin/sh\necho x86sim $* >> {log}\n{x86sim_body}")
            x86sim.chmod(0o755)
            r = subprocess.run([str(XCRUN), "simctl", *args], check=check,
                               capture_output=True, text=True,
                               env={**os.environ, "X86SIM": str(x86sim)})
            return r, log.read_text() if want_log else ""

    def test_spawn_log_stream_routes_to_x86sim(self):
        r, log = self.run_simctl("spawn", "device-a64-ph1", "log", "stream")
        self.assertIn("x86sim spawn device-a64-ph1 log stream", log)

    def test_spawn_passes_the_programs_options_through(self):
        r, log = self.run_simctl("spawn", "booted", "log", "stream",
                                 "--level", "debug", "--style", "compact")
        self.assertIn("x86sim spawn booted log stream --level debug --style compact", log)

    def test_spawn_relays_the_streams_output(self):
        r, _ = self.run_simctl("spawn", "device-a64-ph1", "log", "stream",
                               x86sim_body='echo "evt: hello from logd"\n')
        self.assertIn("hello from logd", r.stdout)

    def test_spawn_passes_on_the_programs_exit_status(self):
        r, _ = self.run_simctl("spawn", "device-a64-ph1", "log", "stream",
                               x86sim_body="exit 7\n", check=False)
        self.assertEqual(r.returncode, 7)

    def test_spawn_streams_as_the_program_writes(self):
        # `log stream` does not exit by itself: its lines must reach the
        # caller's stdout while the shim still runs, not one buffered burst
        # at the end (or nothing, when the capture is killed).
        with tempfile.TemporaryDirectory() as tmp:
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text("#!/bin/sh\necho first-line\nsleep 30\necho last-line\n")
            x86sim.chmod(0o755)
            p = subprocess.Popen([str(XCRUN), "simctl", "spawn", "booted", "log", "stream"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 env={**os.environ, "X86SIM": str(x86sim)})
            try:
                p.stdout.flush()
                fd = p.stdout.fileno()
                import select
                self.assertTrue(select.select([fd], [], [], 5)[0],
                                "no streamed line within 5 s")
                line = p.stdout.readline()
                self.assertEqual(line.strip(), "first-line")
                self.assertIsNone(p.poll(), "shim exited while the stream still runs")
            finally:
                p.terminate()
                p.wait(timeout=5)

    def test_spawn_keeps_program_flags_that_look_like_shim_flags(self):
        # `-j` belongs to the list verbs' JSON output only; after `spawn` it
        # is the program's own flag (log show --style json -j) and must reach
        # the phone unchanged.
        r, log = self.run_simctl("spawn", "booted", "log", "show", "-j")
        self.assertIn("x86sim spawn booted log show -j", log)

    def test_spawn_without_a_device_still_refuses(self):
        r, _ = self.run_simctl("spawn", want_log=False, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not routed", r.stderr)

    def test_logverbose_routes_to_x86sim(self):
        r, log = self.run_simctl("logverbose", "device-a64-ph1", "enable")
        self.assertIn("x86sim logverbose device-a64-ph1 enable", log)

    def test_logverbose_without_a_device_routes_to_the_booted_one(self):
        r, log = self.run_simctl("logverbose", "disable")
        self.assertIn("x86sim logverbose disable", log)


class SimctlEverydayVerbs(unittest.TestCase):
    """The rest of simctl's device verbs route to x86sim: the app-lifecycle
    set CI drivers call (uninstall, get_app_container, appinfo, push,
    privacy, location, addmedia), the data verbs (install_app_data,
    icloud_sync, getenv, upgrade), the reset verbs (erase, clone), and the
    device-settings verbs whose device goes on x86sim's --phone flag
    (ui, status_bar, keychain, pbcopy, pbpaste, openurl)."""

    def run_simctl(self, *args, x86sim_body="", want_log=True, check=True):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text(f"#!/bin/sh\necho x86sim $* >> {log}\n{x86sim_body}")
            x86sim.chmod(0o755)
            r = subprocess.run([str(XCRUN), "simctl", *args], check=check,
                               capture_output=True, text=True,
                               env={**os.environ, "X86SIM": str(x86sim)})
            return r, log.read_text() if want_log else ""

    def test_device_first_verbs_route_to_x86sim(self):
        # x86sim consumes a leading device name on these verbs; the shim
        # passes its argv through unchanged.
        for verb, rest in [
            ("uninstall", ["com.example.app"]),
            ("get_app_container", ["com.example.app", "data"]),
            ("appinfo", ["com.example.app"]),
            ("install_app_data", ["/stage/App.xcappdata"]),
            ("icloud_sync", []),
            ("getenv", ["SIMULATOR_UDID"]),
            ("upgrade", ["iOS 27.2"]),
            ("push", ["com.example.app", "/stage/payload.json"]),
            ("privacy", ["grant", "photos", "com.example.app"]),
            ("location", ["set", "59.33,18.06"]),
            ("addmedia", ["/stage/shot.png"]),
            ("erase", []),
            ("clone", ["Copy of phone1"]),
        ]:
            with self.subTest(verb=verb):
                r, log = self.run_simctl(verb, "booted", *rest)
                want = " ".join(["x86sim", verb, "booted", *rest])
                self.assertIn(want, log)

    def test_phone_flag_verbs_route_the_device_on_dash_phone(self):
        # x86sim's settings verbs take the device on --phone: a bare
        # `x86sim pbcopy booted` would read "booted" as pasteboard text.
        for verb, rest in [
            ("ui", ["appearance", "dark"]),
            ("status_bar", ["override", "--time", "9:41"]),
            ("keychain", ["reset"]),
            ("pbcopy", []),
            ("pbpaste", []),
            ("openurl", ["https://example.com/deep"]),
        ]:
            with self.subTest(verb=verb):
                r, log = self.run_simctl(verb, "booted", *rest)
                want = " ".join(["x86sim --phone booted", verb, *rest])
                self.assertIn(want, log)

    def test_pbcopy_feeds_stdin_not_the_device_name(self):
        # `simctl pbcopy booted` copies stdin to the device pasteboard; the
        # device must land on --phone or x86sim copies the word "booted".
        r, log = self.run_simctl("pbcopy", "booted",
                                 x86sim_body="cat > /dev/null\n")
        self.assertIn("x86sim --phone booted pbcopy", log)
        self.assertNotIn("x86sim pbcopy booted", log)

    def test_io_record_video_routes_and_streams(self):
        # recordVideo runs until Ctrl-C: like spawn it goes through exec so
        # the signal reaches x86sim and it finalizes the file.
        with tempfile.TemporaryDirectory() as tmp:
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text("#!/bin/sh\necho x86sim $* >> /dev/stderr\necho recording\nsleep 30\n")
            x86sim.chmod(0o755)
            log = Path(tmp) / "log"
            p = subprocess.Popen([str(XCRUN), "simctl", "io", "booted",
                                  "recordVideo", str(log / "clip.mov")],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True,
                                 env={**os.environ, "X86SIM": str(x86sim)})
            try:
                import select
                self.assertTrue(select.select([p.stdout.fileno()], [], [], 5)[0],
                                "recordVideo produced no line within 5 s")
                self.assertIn("recording", p.stdout.readline())
                self.assertIsNone(p.poll(), "shim exited while the recording runs")
            finally:
                p.terminate()
                p.wait(timeout=5)

    def test_pbsync_routes_through_exec_until_stopped(self):
        # pbsync holds the pasteboard in sync until Ctrl-C; it streams like
        # spawn, not like a call that exits.
        with tempfile.TemporaryDirectory() as tmp:
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text("#!/bin/sh\necho sync-started\nsleep 30\n")
            x86sim.chmod(0o755)
            p = subprocess.Popen([str(XCRUN), "simctl", "pbsync", "booted"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True,
                                 env={**os.environ, "X86SIM": str(x86sim)})
            try:
                import select
                self.assertTrue(select.select([p.stdout.fileno()], [], [], 5)[0],
                                "pbsync produced no line within 5 s")
                self.assertIn("sync-started", p.stdout.readline())
                self.assertIsNone(p.poll(), "shim exited while pbsync runs")
            finally:
                p.terminate()
                p.wait(timeout=5)

    def test_verbs_without_a_device_still_refuse(self):
        for verb in ["uninstall", "get_app_container", "appinfo", "push",
                     "privacy", "location", "addmedia", "ui", "status_bar",
                     "keychain", "pbcopy", "pbpaste", "openurl", "erase",
                     "clone", "install_app_data", "getenv", "upgrade"]:
            with self.subTest(verb=verb):
                r, _ = self.run_simctl(verb, want_log=False, check=False)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("not routed", r.stderr)

    def test_io_screenshot_still_routes(self):
        r, log = self.run_simctl("io", "booted", "screenshot", "/tmp/s.png")
        self.assertIn("x86sim io booted screenshot /tmp/s.png", log)


DEVICE_MODELS = """\
iPhone 18 Pro                    iPhone19,2    1206x2622 @3.000000x
iPhone SE (3rd generation)       iPhone14,6    1170x2532 @2.000000x
iPad Pro 13-inch (M5)            iPad17,4      2064x2752 @2.000000x
Apple TV 4K 4th generation       AppleTV14,1   1920x1080 @2.000000x  tvOS
"""

PAIRS_LIST = """\
== Device Pairs ==
pair-udid-1 (active, connected)
    Watch: Watch SE (watch-udid)
    Phone: phone1 (device-a64-ph1)
"""


class SimctlListCatalogs(unittest.TestCase):
    """`simctl list` answers the rest of Apple's list surface: devicetypes
    (built from `x86sim device models`, the a64 catalog `device create`
    offers) and pairs (`x86sim list pairs`)."""

    def run_simctl(self, *args, x86sim_body="", want_log=True, check=True):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text(f"#!/bin/sh\necho x86sim $* >> {log}\n{x86sim_body}")
            x86sim.chmod(0o755)
            r = subprocess.run([str(XCRUN), "simctl", *args], check=check,
                               capture_output=True, text=True,
                               env={**os.environ, "X86SIM": str(x86sim)})
            return r, log.read_text() if want_log else ""

    def test_list_devicetypes_reads_x86sim_device_models(self):
        r, log = self.run_simctl(
            "list", "devicetypes",
            x86sim_body=f"cat <<'MODELS'\n{DEVICE_MODELS}MODELS\n")
        self.assertIn("x86sim device models", log)
        self.assertIn("== Device Types ==", r.stdout)
        self.assertIn(
            "iPhone 18 Pro (com.apple.CoreSimulator.SimDeviceType.iPhone-18-Pro)",
            r.stdout)
        self.assertIn(
            "iPhone SE (3rd generation) (com.apple.CoreSimulator.SimDeviceType.iPhone-SE-3rd-generation)",
            r.stdout)
        self.assertIn(
            "iPad Pro 13-inch (M5) (com.apple.CoreSimulator.SimDeviceType.iPad-Pro-13-inch-M5)",
            r.stdout)

    def test_list_devicetypes_json_carries_apple_fields(self):
        r, _ = self.run_simctl(
            "list", "devicetypes", "-j",
            x86sim_body=f"cat <<'MODELS'\n{DEVICE_MODELS}MODELS\n")
        types = {t["name"]: t for t in json.loads(r.stdout)["devicetypes"]}
        phone = types["iPhone 18 Pro"]
        self.assertEqual(phone["identifier"],
                         "com.apple.CoreSimulator.SimDeviceType.iPhone-18-Pro")
        self.assertEqual(phone["shortIdentifier"], "iPhone-18-Pro")
        self.assertEqual(phone["modelIdentifier"], "iPhone19,2")
        self.assertEqual(phone["productFamily"], "iPhone")
        self.assertEqual(types["iPad Pro 13-inch (M5)"]["productFamily"], "iPad")
        self.assertEqual(types["Apple TV 4K 4th generation"]["productFamily"],
                         "Apple TV")

    def test_list_devices_j_points_at_the_devicetype_identifier(self):
        r, _ = self.run_simctl(
            "list", "devices", "-j",
            x86sim_body=f"if [ \"$1 $2\" = \"device list\" ]; then cat <<'DEVICES'\n{DEVICE_LIST}DEVICES\nfi\n")
        devices = json.loads(r.stdout)["devices"][
            "com.apple.CoreSimulator.SimRuntime.iOS-27-2"]
        self.assertEqual(devices[0]["deviceTypeIdentifier"],
                         "com.apple.CoreSimulator.SimDeviceType.iPhone-17")

    def test_list_pairs_routes_to_x86sim_and_relays_its_output(self):
        r, log = self.run_simctl(
            "list", "pairs",
            x86sim_body=f"if [ \"$1 $2\" = \"list pairs\" ]; then cat <<'PAIRS'\n{PAIRS_LIST}PAIRS\nfi\n")
        self.assertIn("x86sim list pairs", log)
        self.assertIn("== Device Pairs ==", r.stdout)
        self.assertIn("pair-udid-1 (active, connected)", r.stdout)

    def test_list_pairs_json_passes_x86sim_the_json_switch(self):
        r, log = self.run_simctl(
            "list", "pairs", "-j",
            x86sim_body='echo \'{"pairs":{"p1":{}}}\'\n')
        self.assertIn("x86sim list pairs --json", log)
        self.assertEqual(json.loads(r.stdout), {"pairs": {"p1": {}}})

    def test_list_available_is_tolerated_as_a_filter(self):
        # Apple's `simctl list devices available` filters by availability;
        # every phone x86Sim lists is available, so the filter is a no-op.
        r, _ = self.run_simctl(
            "list", "devices", "available",
            x86sim_body=f"if [ \"$1 $2\" = \"device list\" ]; then cat <<'DEVICES'\n{DEVICE_LIST}DEVICES\nfi\n")
        self.assertIn("== Devices ==", r.stdout)
        self.assertIn("phone1", r.stdout)

class SimctlPairAndQueryVerbs(unittest.TestCase):
    """pidof routes device-first like the app verbs; the pair family and
    diagnose pass their argv through to x86sim verbatim (x86sim's pairs and
    simdevice mains parse `pair <watch> <phone>` themselves)."""

    def run_simctl(self, *args, check=True):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text(f"#!/bin/sh\necho x86sim $* >> {log}\n")
            x86sim.chmod(0o755)
            r = subprocess.run([str(XCRUN), "simctl", *args], check=check,
                               capture_output=True, text=True,
                               env={**os.environ, "X86SIM": str(x86sim)})
            return r, log.read_text()

    def test_pidof_routes_device_first(self):
        r, log = self.run_simctl("pidof", "booted", "com.example.app")
        self.assertIn("x86sim pidof booted com.example.app", log)

    def test_pair_verbs_pass_their_args_through_verbatim(self):
        # watch+phone pairing is x86sim's own argument contract: the shim
        # relays `simctl pair <watch> <phone>` untouched.
        for verb, rest in [
            ("pair", ["device-a64-w1", "device-a64-ph1"]),
            ("unpair", ["pair-uuid-1"]),
            ("pair_activate", ["pair-uuid-1"]),
            ("pair_set", ["add", "device-a64-w1", "device-a64-ph1"]),
        ]:
            with self.subTest(verb=verb):
                r, log = self.run_simctl(verb, *rest)
                want = " ".join(["x86sim", verb, *rest])
                self.assertIn(want, log)

    def test_diagnose_passes_its_args_through_verbatim(self):
        r, log = self.run_simctl("diagnose", "-l", "-b", "device-a64-ph1")
        self.assertIn("x86sim diagnose -l -b device-a64-ph1", log)

    def test_pair_and_diagnose_refuse_without_x86sim(self):
        for verb in ("pidof", "pair", "diagnose"):
            with self.subTest(verb=verb):
                with tempfile.TemporaryDirectory() as tmp:
                    r = subprocess.run([str(XCRUN), "simctl", verb, "booted"],
                                       capture_output=True, text=True,
                                       env={**os.environ, "X86SIM": str(Path(tmp) / "absent")})
                self.assertEqual(r.returncode, 1)
                self.assertIn(f"xcrun simctl {verb}: needs x86Sim", r.stderr)

MODELS_LIST = """\
iPhone 17                     iPhone17,4   1206x2622 @3x
iPhone 17 Pro                 iPhone17,1   1206x2622 @3x
iPad Pro 13-inch (M5)         iPad17,1     2064x2752 @2x
"""


class SimctlCreateDelete(unittest.TestCase):
    """`simctl create NAME DEVICETYPE RUNTIME` maps Apple's devicetype and
    runtime identifiers onto `x86sim device create --model --ios`, and prints
    the new device's folder (the udid `list devices` reports). `simctl
    delete` routes each device to `x86sim device delete`."""

    def run_simctl(self, *args, x86sim_body=""):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            x86sim = Path(tmp) / "x86sim"
            x86sim.write_text(f"#!/bin/sh\necho x86sim $* >> {log}\n{x86sim_body}")
            x86sim.chmod(0o755)
            r = subprocess.run([str(XCRUN), "simctl", *args], check=False,
                               capture_output=True, text=True,
                               env={**os.environ, "X86SIM": str(x86sim)})
            return r, log.read_text() if log.exists() else ""

    MODELS = f'if [ "$1 $2" = "device models" ]; then cat <<\'M\'\n{MODELS_LIST}M\nfi\n'

    def test_create_maps_devicetype_name_and_runtime_version(self):
        r, log = self.run_simctl(
            "create", "CI Phone", "iPhone 17 Pro", "iOS 27.2",
            x86sim_body=self.MODELS +
            'if [ "$1 $2" = "device create" ]; then echo /x/var/device-a64-ci-phone; fi\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('x86sim device create --model iPhone 17 Pro --ios 27.2 CI Phone', log)
        self.assertEqual(r.stdout.strip(), "device-a64-ci-phone")

    def test_create_maps_apples_identifiers(self):
        r, log = self.run_simctl(
            "create", "CI Phone", "com.apple.CoreSimulator.SimDeviceType.iPhone-17-Pro",
            "com.apple.CoreSimulator.SimRuntime.iOS-27-2",
            x86sim_body=self.MODELS +
            'if [ "$1 $2" = "device create" ]; then echo /x/var/device-a64-ci-phone; fi\n')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('x86sim device create --model iPhone 17 Pro --ios 27.2 CI Phone', log)

    def test_create_keeps_x86sims_failure(self):
        r, log = self.run_simctl(
            "create", "CI Phone", "No Such Phone", "27.2",
            x86sim_body=self.MODELS +
            'if [ "$1 $2" = "device create" ]; then echo "device create: --model one of: iPhone 17, iPhone 17 Pro" >&2; exit 1; fi\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn("--model one of:", r.stderr)

    def test_delete_routes_each_device(self):
        r, log = self.run_simctl("delete", "device-a64-ph1", "device-a64-ph2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("x86sim device delete device-a64-ph1", log)
        self.assertIn("x86sim device delete device-a64-ph2", log)

    def test_delete_stops_on_failure(self):
        r, log = self.run_simctl(
            "delete", "device-a64-ph1", "device-a64-ph2",
            x86sim_body='if [ "$3" = "device-a64-ph1" ]; then echo "no device" >&2; exit 1; fi\n')
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("device-a64-ph2", log)

    def test_rename_stays_refused(self):
        r, _ = self.run_simctl("rename", "device-a64-ph1", "new name")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not routed", r.stderr)
