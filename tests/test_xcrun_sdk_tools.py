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


class XcrunSwiftc(unittest.TestCase):
    """`xcrun swiftc` must cross-compile for the SDK it picked, like clang:
    -target/-sdk injected when the caller does not name them, and the
    bundle's iOS stdlib as -resource-dir when it ships — never a bare host
    swiftc producing a Linux binary for an iOS intent."""

    def sdk_tree(self, tmp, with_res=True):
        bundle = XcrunSdkTools().sdk_tree(tmp)
        if with_res:
            (bundle / "Developer" / "Toolchains" / "XcodeDefault.xctoolchain"
             / "usr" / "lib" / "swift").mkdir(parents=True)
        return bundle

    def run_xcrun_swiftc(self, bundle, tmp, *args):
        bindir = Path(tmp) / "bin"
        bindir.mkdir(exist_ok=True)
        stub = bindir / "swiftc"
        stub.write_text("#!/bin/sh\necho SWIFTC $*\n")
        stub.chmod(0o755)
        return subprocess.run([str(XCRUN), "swiftc", *args], capture_output=True, text=True,
                              env={**os.environ, "DARWIN_SDK_BUNDLE": str(bundle),
                                   "PATH": f"{bindir}:{os.environ['PATH']}"})

    def test_swiftc_gets_the_ios_target_sdk_and_resource_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_xcrun_swiftc(self.sdk_tree(tmp), tmp, "-o", "out", "main.swift")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("-target arm64-apple-ios", r.stdout)
        self.assertIn("-sdk ", r.stdout)
        self.assertIn("iPhoneOS.sdk", r.stdout)
        self.assertIn("-resource-dir ", r.stdout)
        self.assertIn("XcodeDefault.xctoolchain/usr/lib/swift", r.stdout)

    def test_swiftc_keeps_the_callers_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_xcrun_swiftc(self.sdk_tree(tmp), tmp,
                                      "-target", "x86_64-apple-ios18.0-simulator", "main.swift")
        self.assertIn("x86_64-apple-ios18.0-simulator", r.stdout)
        self.assertNotIn("arm64-apple-ios -", r.stdout)

    def test_swiftc_without_bundle_res_still_injects_target_and_sdk(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_xcrun_swiftc(self.sdk_tree(tmp, with_res=False), tmp, "main.swift")
        self.assertIn("-target arm64-apple-ios", r.stdout)
        self.assertIn("iPhoneOS.sdk", r.stdout)
        self.assertNotIn("-resource-dir", r.stdout)

    def test_swift_frontend_keeps_frontend_first(self):
        # argv[1] keys frontend mode in swift's driver.cpp; injected flags must land after it.
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp) / "bin"
            bindir.mkdir()
            stub = bindir / "swift-frontend"
            stub.write_text("#!/bin/sh\necho FRONTEND $*\n")
            stub.chmod(0o755)
            r = subprocess.run([str(XCRUN), "swift-frontend", "-frontend", "-c", "x.swift"],
                               capture_output=True, text=True,
                               env={**os.environ, "DARWIN_SDK_BUNDLE": str(self.sdk_tree(tmp)),
                                    "PATH": f"{bindir}:{os.environ['PATH']}"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("FRONTEND -frontend "), r.stdout)


if __name__ == "__main__":
    unittest.main()
