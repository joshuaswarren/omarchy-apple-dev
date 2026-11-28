"""Tests for the pure-Python sdk-free helpers: plist fixups, the stdlib source-list
generators, the apinotes installer, and the overlay source patcher.

Every script is driven as a subprocess against fabricated fixture trees — no
swift toolchain, no Swift source checkout, no SDK.
"""
import os
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SDKFREE = ROOT / "sdk-free"
SWIFT = SDKFREE / "swift"


def run(script, *args, env=None, check=True):
    e = dict(os.environ)
    e.update(env or {})
    r = subprocess.run([sys.executable, str(script), *map(str, args)],
                       capture_output=True, text=True, env=e)
    if check:
        assert r.returncode == 0, f"{script.name} rc={r.returncode}\n{r.stderr}"
    return r


def write(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


GYB_STUB = """#!/usr/bin/env python3
import sys, shutil
out = sys.argv[sys.argv.index('-o') + 1]
shutil.copy(sys.argv[-1], out)
"""


class FixPlist(unittest.TestCase):
    def test_strips_module_prefix_everywhere(self):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "in.plist"
            data = {"NSPrincipalClass": "$(PRODUCT_MODULE_NAME).AppDelegate",
                    "deep": {"x": ["a", "$(PRODUCT_MODULE_NAME).SceneDelegate", 3]},
                    "plain": "unchanged"}
            src.write_bytes(plistlib.dumps(data))
            out = Path(t) / "out.plist"
            run(SDKFREE / "fixplist.py", src, out)
            got = plistlib.loads(out.read_bytes())
            self.assertEqual(got["NSPrincipalClass"], "AppDelegate")
            self.assertEqual(got["deep"]["x"], ["a", "SceneDelegate", 3])
            self.assertEqual(got["plain"], "unchanged")


class SetMin(unittest.TestCase):
    def test_sets_minimum_on_every_framework(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for fw in ("App.framework", "Flutter.framework"):
                (root / fw).mkdir()
                (root / fw / "Info.plist").write_bytes(
                    plistlib.dumps({"CFBundleName": fw.split(".")[0]}))
            (root / "not-a-framework.plist").write_bytes(plistlib.dumps({}))
            r = run(SDKFREE / "setmin.py", root, "17.0")
            for fw in ("App.framework", "Flutter.framework"):
                info = plistlib.loads((root / fw / "Info.plist").read_bytes())
                self.assertEqual(info["MinimumOSVersion"], "17.0")
            self.assertIn("App.framework", r.stdout)
            self.assertNotIn("MinimumOSVersion",
                             plistlib.loads((root / "not-a-framework.plist").read_bytes()))


class Features(unittest.TestCase):
    def test_prints_flag_pairs_from_cmake(self):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t)
            write(src / "stdlib/public/core/CMakeLists.txt",
                  '"-enable-experimental-feature" "NoncopyableGenerics"\n'
                  '"-enable-experimental-feature" "Embedded"\n'
                  '"-enable-upcoming-feature" "ConciseMagicFile"\n')
            r = run(SWIFT / "features.py", src,
                    "public/core/CMakeLists.txt")
            self.assertEqual(r.stdout.split(),
                             ["-enable-experimental-feature", "NoncopyableGenerics",
                              "-enable-upcoming-feature", "ConciseMagicFile"])


class MkCore(unittest.TestCase):
    def _tree(self, t):
        src = Path(t) / "src"
        core = src / "stdlib/public/core"
        core.mkdir(parents=True)
        write(core / "CMakeLists.txt",
              'NORMAL "Array.swift"\n'
              'NORMAL "Sort.swift"  # stable only\n'
              'EMBEDDED "EmbeddedArray.swift"\n'
              'NORMAL "Ints.swift.gyb"\n')
        for n in ("Array.swift", "Sort.swift", "EmbeddedArray.swift",
                  "Ints.swift.gyb", "SIMDVector.swift",
                  "SIMDIntegerConcreteOperations.swift.gyb",
                  "SIMDFloatConcreteOperations.swift.gyb",
                  "SIMDMaskConcreteOperations.swift.gyb",
                  "SIMDVectorTypes.swift.gyb"):
            (core / n).write_text("// " + n)
        write(src / "utils/gyb.py", GYB_STUB)
        gen = Path(t) / "gen"
        return src, gen, core

    def test_lists_sources_and_gyb_outputs(self):
        with tempfile.TemporaryDirectory() as t:
            src, gen, core = self._tree(t)
            r = run(SWIFT / "mk-core.py",
                    env={"SWIFT_SRC": str(src), "SWIFT_GEN": str(gen)})
            files = r.stdout.split()
            self.assertIn(str(core / "Array.swift"), files)
            self.assertIn(str(core / "Sort.swift"), files)
            # gyb outputs land under GEN with the .gyb suffix stripped
            self.assertIn(str(gen / "core/Ints.swift"), files)
            self.assertIn(str(gen / "core/SIMDVectorTypes.swift"), files)
            # Embedded names are dropped even though the EMBEDDED block is read
            self.assertNotIn(str(core / "EmbeddedArray.swift"), files)

    def test_missing_source_is_fatal(self):
        with tempfile.TemporaryDirectory() as t:
            src, gen, _ = self._tree(t)
            (src / "stdlib/public/core/Sort.swift").unlink()
            r = run(SWIFT / "mk-core.py",
                    env={"SWIFT_SRC": str(src), "SWIFT_GEN": str(gen)}, check=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("MISSING Sort.swift", r.stderr)


class MkConc(unittest.TestCase):
    def test_skips_platform_executors_and_missing(self):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "src"
            conc = src / "stdlib/public/Concurrency"
            conc.mkdir(parents=True)
            write(conc / "CMakeLists.txt",
                  "Task.swift\n"
                  "PlatformExecutorLinux.swift\n"
                  "PlatformExecutorCooperative.swift\n"
                  "NotThere.swift\n"
                  "AsyncStream.swift.gyb\n")
            for n in ("Task.swift", "PlatformExecutorLinux.swift",
                      "AsyncStream.swift.gyb"):
                (conc / n).write_text("// " + n)
            write(src / "utils/gyb.py", GYB_STUB)
            gen = Path(t) / "gen"
            r = run(SWIFT / "mk-conc.py",
                    env={"SWIFT_SRC": str(src), "SWIFT_GEN": str(gen)})
            files = r.stdout.split()
            self.assertIn(str(conc / "Task.swift"), files)
            self.assertIn(str(gen / "conc/AsyncStream.swift"), files)
            # platform executors are skipped even when the file exists;
            # a missing file is warned, not fatal (unlike mk-core)
            self.assertNotIn(str(conc / "PlatformExecutorLinux.swift"), files)
            self.assertIn("missing NotThere.swift", r.stderr)
            self.assertEqual(r.returncode, 0)


class OverlayApinotes(unittest.TestCase):
    def test_inserts_bridge_and_swiftnames_to_all_dests(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            mock = t / "mock"
            mock.mkdir()
            write(mock / "Foundation.apinotes",
                  "Classes:\n- Name: NSObject\nTags:\n- Name: Old\n")
            write(mock / "CoreGraphics.apinotes", "Name: CoreGraphics\n")
            fw, res = t / "Frameworks", t / "res"
            run(SWIFT / "overlay-apinotes.py", mock, fw, res)
            dests = [fw / "Foundation.framework/Headers/Foundation.apinotes",
                     fw / "Foundation.framework/Modules/Foundation.apinotes",
                     fw / "Foundation.framework/Foundation.apinotes",
                     res / "Foundation.apinotes"]
            for d in dests:
                s = d.read_text()
                self.assertIn("Classes:\n- Name: NSData\n  SwiftBridge: Data", s)
                self.assertIn("SwiftName: NSString.CompareOptions", s)
                self.assertEqual(s.count("SwiftName:"), 10)
            self.assertEqual((res / "CoreGraphics.apinotes").read_text(),
                             "Name: CoreGraphics\n")

    def test_drifted_notes_stop_the_build(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            mock = t / "mock"
            mock.mkdir()
            write(mock / "Foundation.apinotes", "Name: Foundation\n")
            r = run(SWIFT / "overlay-apinotes.py", mock, t / "fw", t / "res",
                    check=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("drifted", r.stderr)


class MkFoundationSrc(unittest.TestCase):
    def _foundation(self):
        return ("@_exported import Foundation // Clang module\n"
                "extension NSObject : CustomStringConvertible {}\n"
                "extension NSObject : CustomDebugStringConvertible {}\n"
                "extension AnyHashable : _ObjectiveCBridgeable {\n"
                "  var x: Int { 1 }\n}\n")

    def test_patches_and_removes_then_adds_objectivec(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            srcdir = t / "src/stdlib/public/Darwin/Foundation"
            srcdir.mkdir(parents=True)
            write(srcdir / "Foundation.swift", self._foundation())
            out = t / "out"
            r = run(SWIFT / "mk-foundation-src.py", "Foundation",
                    env={"SWIFT53_SRC": str(t / "src"), "SWIFT53_OUT": str(out)})
            s = (out / "Foundation.swift").read_text()
            self.assertIn("@_exported import ObjectiveC", s)
            self.assertNotIn("CustomStringConvertible", s)
            self.assertNotIn("_ObjectiveCBridgeable", s)
            self.assertIn("1 files into", r.stdout)

    def test_patch_miss_is_fatal(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            srcdir = t / "src/stdlib/public/Darwin/Foundation"
            srcdir.mkdir(parents=True)
            # NSDictionary is in the patch list; a file without the patch
            # target must stop the build, not silently pass.
            write(srcdir / "NSDictionary.swift", "struct X {}\n")
            r = run(SWIFT / "mk-foundation-src.py", "NSDictionary",
                    env={"SWIFT53_SRC": str(t / "src"), "SWIFT53_OUT": str(t / "out")},
                    check=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("PATCH MISS NSDictionary", r.stderr)


class OverlayFixHeaders(unittest.TestCase):
    FOUNDATION = """#import <objc/NSObject.h>
#import <objc/NSObjCRuntime.h>
#define NS_ENUM(...) _NSEO_PICK(__VA_ARGS__, _NSEO_2, _NSEO_1)(__VA_ARGS__)
#define NS_OPTIONS(...) _NSEO_PICK(__VA_ARGS__, _NSEO_2, _NSEO_1)(__VA_ARGS__)
typedef NSString *NSErrorDomain __attribute__((swift_wrapper(struct)));
typedef NSString *NSErrorUserInfoKey __attribute__((swift_wrapper(struct)));
typedef int32_t OSStatus; typedef unsigned char Boolean;
@interface NSBundle :
@end
@interface NSTimer :
@end
typedef NS_OPTIONS(NSUInteger, NSStringCompareOptions) {
  NSCaseInsensitiveSearch = 1
};
typedef NS_ENUM(NSUInteger, NSStringEncoding) {
  NSASCIIStringEncoding = 1
};
typedef struct _NSRange { NSUInteger location; NSUInteger length; } NSRange;
static inline NSRange NSMakeRange(NSUInteger loc, NSUInteger len) { return (NSRange){loc, len}; }
@interface NSArray
@property(readonly) NSUInteger count;
@end
@interface NSSet
@property(readonly) NSUInteger count;
@end
@interface NSDictionary
@property(readonly) NSUInteger count;
+ (instancetype)dictionaryWithObjects:(const ObjectType _Nonnull[_Nonnull])objects forKeys:(const KeyType<NSCopying> _Nonnull[_Nonnull])keys count:(NSUInteger)cnt;
@end
@interface NSMutableArray
@property NSUInteger length;
- (NSUInteger)countByEnumeratingWithState:(NSFastEnumerationState *)state objects:(id __unsafe_unretained _Nullable[_Nullable])buffer count:(NSUInteger)len;
@end
@interface NSString : NSObject <NSCopying, NSMutableCopying, NSSecureCoding>
@property(readonly) NSUInteger length;
@end
@interface NSMutableString
- (void)appendBytes:(const void *)bytes length:(NSUInteger)length;
@end
@interface NSData
- (instancetype)initWithBytes:(nullable const void *)bytes length:(NSUInteger)length;
@property(readonly) NSUInteger length;
+ (instancetype)dataWithBytes:(nullable const void *)bytes length:(NSUInteger)length;
+ (instancetype)dataWithBytesNoCopy:(void *)bytes length:(NSUInteger)length freeWhenDone:(BOOL)b;
- (void)getBytes:(void *)buffer length:(NSUInteger)length;
+ (nullable instancetype)dataWithLength:(NSUInteger)length;
@end
@interface NSMutableData
- (void)setLength:(NSUInteger)length;
- (void)replaceBytesInRange:(NSRange)range withBytes:(const void *)bytes length:(NSUInteger)replacementLength;
@end
@interface NSUserDefaults
- (void)setObject:(nullable id)value forKey:(NSString *)defaultName;
- (void)setBool:(BOOL)value forKey:(NSString *)defaultName;
@end
@interface NSURL
@property(readonly, copy) NSString *absoluteString;
- (NSURL *)URLByAppendingPathComponent:(NSString *)pathComponent;
@end
"""

    def test_foundation_patches_apply_and_renames_count(self):
        with tempfile.TemporaryDirectory() as t:
            h = Path(t) / "Foundation.h"
            h.write_text(self.FOUNDATION)
            r = run(SWIFT / "overlay-fix-headers.py", "foundation", h)
            s = h.read_text()
            self.assertIn('__attribute__((swift_name("Bundle"))) @interface NSBundle :', s)
            self.assertIn('swift_name("NSString.CompareOptions")', s)
            self.assertIn("swift_bridged_typedef", s)
            self.assertIn("NSInteger location; NSInteger length", s)
            self.assertIn("_Bool Boolean", s)
            self.assertIn("@import ObjectiveC", s)
            self.assertIn("(NSInteger)countByEnumeratingWithState", s)
            self.assertEqual(s.count("@property(readonly) NSInteger count;"), 3)
            self.assertIn("renamed 3 of 16", r.stderr)  # the printed count is the NSUInteger-count tally, not the rename tally

    def test_foundation_drift_stops_the_build(self):
        with tempfile.TemporaryDirectory() as t:
            h = Path(t) / "Foundation.h"
            h.write_text("// no patchable text\n")
            r = run(SWIFT / "overlay-fix-headers.py", "foundation", h, check=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("drifted", r.stderr)

    def test_cf_and_uikit(self):
        with tempfile.TemporaryDirectory() as t:
            cf = Path(t) / "CF.h"
            cf.write_text("typedef unsigned char    Boolean;\n")
            run(SWIFT / "overlay-fix-headers.py", "cf", cf)
            self.assertIn("typedef _Bool Boolean;", cf.read_text())

            uk = Path(t) / "UIKit.h"
            uk.write_text(
                "typedef NSString *UIApplicationOpenURLOptionsKey __attribute__((swift_wrapper(struct)));\n"
                "typedef NSString *UIApplicationOpenExternalURLOptionsKey __attribute__((swift_wrapper(struct)));\n"
                "- (BOOL)canOpenURL:(NSURL *)url;\n"
                "- (void)openURL:(NSURL *)url options:(NSDictionary<UIApplicationOpenExternalURLOptionsKey, id> *)options completionHandler:(void (^_Nullable)(BOOL success))completion;\n"
                "UIKIT_EXTERN NSString *const UIApplicationLaunchOptionsURLKey;\n")
            run(SWIFT / "overlay-fix-headers.py", "uikit", uk)
            s = uk.read_text()
            self.assertIn('swift_name("UIApplication.OpenExternalURLOptionsKey")', s)
            self.assertIn('swift_name("open(_:options:completionHandler:)")', s)
            self.assertIn("UIApplicationOpenURLOptionUniversalLinksOnly", s)


if __name__ == "__main__":
    unittest.main()
