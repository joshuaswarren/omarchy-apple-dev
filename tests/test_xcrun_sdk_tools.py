"""flutter/shims/xcrun: tools installed into the SDK bundle's platform
usr/bin (actool, ibtool, momc, xcstringstool — install-toolchain.sh's
install_darwin_tools) resolve for `xcrun tool` and `xcrun --find tool`,
and flags after the tool name reach the tool, not xcrun's own parser."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

XCRUN = Path(__file__).resolve().parent.parent / "flutter" / "shims" / "xcrun"


class XcrunSdkTools(unittest.TestCase):
    def sdk_tree(self, tmp):
        bundle = Path(tmp) / "darwin.artifactbundle"
        usrbin = bundle / "Developer" / "Platforms" / "iPhoneOS.platform" / "Developer" / "usr" / "bin"
        usrbin.mkdir(parents=True)
        sdk = bundle / "Developer" / "Platforms" / "iPhoneOS.platform" / "Developer" / "SDKs" / "iPhoneOS.sdk"
        sdk.mkdir(parents=True)
        (sdk / "SDKSettings.json").write_text('{"Version":"27.2"}\n')
        tool = usrbin / "faketool"
        tool.write_text("#!/bin/sh\necho faketool-ran $*\n")
        tool.chmod(0o755)
        return bundle

    def run_xcrun(self, bundle, *args):
        return subprocess.run([str(XCRUN), *args], capture_output=True, text=True,
                              env={**os.environ, "DARWIN_SDK_BUNDLE": str(bundle)})

    def test_find_resolves_the_platform_usr_bin(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_xcrun(self.sdk_tree(tmp), "--find", "faketool")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.strip().endswith("Developer/usr/bin/faketool"), r.stdout)

    def test_xcrun_tool_runs_the_platform_usr_bin(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_xcrun(self.sdk_tree(tmp), "faketool", "one", "two")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "faketool-ran one two")

    def test_version_flag_after_the_tool_reaches_the_tool(self):
        # `xcrun --version` is xcrun's own; `xcrun faketool --version` is the tool's.
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_xcrun(self.sdk_tree(tmp), "faketool", "--version")
        self.assertEqual(r.stdout.strip(), "faketool-ran --version")

    def test_own_version_flag_still_prints_xcruns(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_xcrun(self.sdk_tree(tmp), "--version")
        self.assertIn("xcrun version", r.stdout)

    def test_sdk_flag_after_the_tool_reaches_the_tool(self):
        # `xcrun --sdk macosx clang` picks the SDK; `xcrun faketool --sdk x` is the tool's arg.
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_xcrun(self.sdk_tree(tmp), "faketool", "--sdk", "abc")
        self.assertEqual(r.stdout.strip(), "faketool-ran --sdk abc")


if __name__ == "__main__":
    unittest.main()
