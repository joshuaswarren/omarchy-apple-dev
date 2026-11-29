"""End-to-end coverage of tools/simctl-remote.sh over stub tools.

The script is a two-hop orchestration: (1) a heredoc piped into the Arch chroot
runner (ARCHRUN --user bash -s) that SwiftPM-builds the app as a library, links it
with the SDK's ld64.lld under -Wl,-adhoc_codesign, writes Info.plist + PkgInfo and
tarballs <name>.app; (2) scp push, an ssh heredoc that simctl boots/installs/
launches/screenshots, and an scp pull of the png.

Stubs: ARCHRUN cats its stdin to a log and fabricates the tarball the outer
script scp's; ssh logs argv and cats the remote heredoc to a log; scp copies
between a fake remote stage dir and local paths. The heredoc contents are the
contract being asserted (build flags, plist keys, simctl verbs).
"""

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "simctl-remote.sh"


def stub(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def make_env(tmp: Path, *, sim_mac="me@macsim", extra=None) -> dict:
    home = tmp / "home"
    bin_dir = tmp / "bin"
    bin_dir.mkdir(parents=True)
    ch = home / "tmp/apple-dev/arch/root.x86_64/home/builder"
    (ch / "apps/HelloOmarchy").mkdir(parents=True)
    (ch / "apps/HelloOmarchy/xtool.yml").write_text(
        "bundleID: com.example.hello\n")
    remote = tmp / "remote"
    remote.mkdir()

    arch_log = tmp / "arch.log"
    ssh_log = tmp / "ssh.log"

    # archrun: log the heredoc, then produce the tarball the script scp's.
    stub(tmp / "archrun.sh", """#!/bin/sh
cat >> __ARCHLOG__
mkdir -p "__CH__/apps/HelloOmarchy"
tar czf "__CH__/HelloOmarchy-sim.tgz" -C "__CH__/apps/HelloOmarchy" .
""".replace("__ARCHLOG__", str(arch_log)).replace("__CH__", str(ch)))

    # ssh: log argv; a 'bash -s' call reads its heredoc into the ssh log and
    # answers the remote stage with a fabricated screenshot.
    stub(bin_dir / "ssh", """#!/bin/sh
echo "ssh $*" >> __SSHLOG__
if [ "$2" = "bash" ]; then
  cat >> __SSHLOG__
  mkdir -p "__REMOTE__/simstudy-HelloOmarchy"
  printf 'PNG' > "__REMOTE__/simstudy-HelloOmarchy/HelloOmarchy-sim.png"
fi
""".replace("__SSHLOG__", str(ssh_log)).replace("__REMOTE__", str(remote)))

    # scp: user@host:path/... means remote side; map /tmp/... to the fake remote dir.
    stub(bin_dir / "scp", """#!/bin/sh
src=; dst=
while [ $# -gt 0 ]; do
  case $1 in
    -l) shift 2 ;;
    -*) shift ;;
    *) if [ -z "$src" ]; then src=$1; else dst=$1; fi; shift ;;
  esac
done
case $src in
  *:*/*) rel=${src#*:}; rel=${rel#/}; rel=${rel#tmp/}; cp "__REMOTE__/$rel" "$dst" ;;
  *) rel=${dst#*:}; rel=${rel#/}; rel=${rel#tmp/}; mkdir -p "__REMOTE__/$rel"; cp "$src" "__REMOTE__/$rel/" ;;
esac
""".replace("__REMOTE__", str(remote)))

    env = os.environ.copy()
    env.update({
        "HOME": str(home),
        "PATH": "%s:%s" % (bin_dir, env["PATH"]),
        "ARCHRUN": str(tmp / "archrun.sh"),
        "SIM_MAC": sim_mac,
    })
    if extra:
        env.update(extra)
    return env, dict(arch_log=arch_log, ssh_log=ssh_log, remote=remote, home=home)


class SimctlRemote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = Path(self.tmp.name)

    def run_script(self, env, *args):
        return subprocess.run(["bash", str(SCRIPT), *args], env=env,
                              capture_output=True, text=True)

    def test_full_pipeline(self):
        env, f = make_env(self.t)
        r = self.run_script(env)
        self.assertEqual(r.returncode, 0, r.stderr[:2000])

        arch = f["arch_log"].read_text()
        # Chroot build contract.
        self.assertIn("swift build -c release --swift-sdk arm64-apple-ios-simulator", arch)
        self.assertIn("ld64.lld", arch)
        self.assertIn("-Wl,-adhoc_codesign", arch)
        self.assertIn("platform_version,ios-simulator,17.0,27.0", arch)
        self.assertIn("arm64-apple-ios17.0-simulator", arch)
        self.assertIn("-lclang_rt.iossim", arch)
        self.assertIn("<key>CFBundleIdentifier</key><string>com.example.hello</string>",
                      arch)
        self.assertIn("APPL?????", arch)
        self.assertIn("HelloOmarchy-sim.tgz", arch)

        remote = f["ssh_log"].read_text()
        self.assertIn("mkdir -p /tmp/simstudy-HelloOmarchy", remote)
        self.assertIn("xcrun simctl boot 'iPhone 17 Pro'", remote)
        self.assertIn("xcrun simctl install booted", remote)
        self.assertIn("xcrun simctl launch booted 'com.example.hello'", remote)
        self.assertIn("xcrun simctl io booted screenshot", remote)

        # Tarball was pushed; screenshot pulled and announced.
        self.assertTrue((f["remote"] / "simstudy-HelloOmarchy"
                         / "HelloOmarchy-sim.tgz").exists())
        self.assertIn("screenshot: ", r.stdout)
        Path("/tmp/HelloOmarchy-sim.png").unlink(missing_ok=True)

    def test_screenshot_path_and_device_env(self):
        env, f = make_env(self.t, extra={
            "SIM_DEVICE": "iPhone Air",
            "SIM_OUT": str(self.t / "custom.png"),
            "SIM_BUNDLE_ID": "dev.test.override",
        })
        r = self.run_script(env, "apps/HelloOmarchy")
        self.assertEqual(r.returncode, 0, r.stderr[:2000])
        remote = f["ssh_log"].read_text()
        self.assertIn("xcrun simctl boot 'iPhone Air'", remote)
        self.assertIn("xcrun simctl launch booted 'dev.test.override'", remote)
        self.assertTrue((self.t / "custom.png").exists())
        self.assertIn("screenshot: %s" % (self.t / "custom.png"), r.stdout)

    def test_default_out_lands_in_tmp(self):
        env, f = make_env(self.t)
        r = self.run_script(env)
        self.assertEqual(r.returncode, 0, r.stderr[:2000])
        self.assertTrue(Path("/tmp/HelloOmarchy-sim.png").exists())
        Path("/tmp/HelloOmarchy-sim.png").unlink()

    def test_requires_sim_mac(self):
        env, _ = make_env(self.t)
        del env["SIM_MAC"]
        r = self.run_script(env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("SIM_MAC", r.stderr)

    def test_requires_archrun(self):
        env, _ = make_env(self.t)
        env["ARCHRUN"] = str(self.t / "nonexistent.sh")
        r = self.run_script(env)
        self.assertEqual(r.returncode, 1)
        self.assertIn("archrun not found", r.stderr)

    def test_bundle_id_from_xtool_yml(self):
        # Covered implicitly by test_full_pipeline via CFBundleIdentifier, but the
        # awk extraction is the contract: drop SIM_BUNDLE_ID and change the yml.
        env, f = make_env(self.t)
        ch = f["home"] / "tmp/apple-dev/arch/root.x86_64/home/builder"
        (ch / "apps/HelloOmarchy/xtool.yml").write_text("bundleID: dev.from.yml\n")
        r = self.run_script(env)
        self.assertEqual(r.returncode, 0, r.stderr[:2000])
        self.assertIn("dev.from.yml", f["ssh_log"].read_text())


if __name__ == "__main__":
    unittest.main()
