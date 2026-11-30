"""The .xctestrun Xcode 27.2's build-for-testing writes, from the one Swift Build (sweetpad) wrote: what CI scripts
and `xcodebuild test-without-building -xctestrun` see.

Xcode's rules (its own files, simulator builds):
  - name: <Scheme>_<sdk><version>-<arch>.xctestrun for a scheme without test plans (FormatVersion 1: one top-level
    dict per test target, RunOrder, TestInteropMode; ContainerInfo in __xctestrun_metadata__), and one
    <Scheme>_<Plan>_<sdk><version>-<arch>.xctestrun per test plan of the scheme (FormatVersion 2: TestConfigurations,
    TestPlan {IsDefault, Name}, CodeCoverageBuildableInfos at the top)
  - every target lists the products of every target (DependentProductPaths, sorted), the bundle identifiers of the
    apps and test bundles (BundleIdentifiersForCrashReportEmphasis; not the UI runners'), the apps' process names
    (ProcessNamesForCrashReportCollection), Xcode's fixed environment (EnvironmentVariables), the runtime's Main
    Thread Checker in DYLD_INSERT_LIBRARIES (TestingEnvironmentVariables), and Xcode's defaults (600 s allowance,
    timeouts off, screen recording, diagnostics on failure)
"""
import glob
import os
import plistlib

XCODE_ENV = {"APP_DISTRIBUTOR_ID_OVERRIDE": "com.apple.AppStore", "DYLD_INSERT_LIBRARIES": "/usr/lib/libRPAC.dylib",
             "IDE_CHOSEN_LOGGING_METHOD": "1", "OS_ACTIVITY_DT_MODE": "YES", "PERFC_ENABLE_EXTENDED_DIAGNOSTIC_FORMAT": "1",
             "PERFC_ENABLE_PROFILE_MODE": "1", "PERFC_RESET_INSERT_LIBRARIES": "1", "PERFC_SUPPRESS_SYSTEM_REPORTS": "1",
             "SQLITE_ENABLE_THREAD_ASSERTIONS": "1", "TERM": "dumb"}
SDK_PLATFORM = {"iphonesimulator": "iPhoneSimulator", "appletvsimulator": "AppleTVSimulator",
                "watchsimulator": "WatchSimulator", "xrsimulator": "XRSimulator"}
PLAT_DIR = {"iphonesimulator": "Debug-iphonesimulator"}

# target keys in the order Xcode's plist has them (plistlib sorts anyway)
V1_ONLY = ("RunOrder", "TestInteropMode")


def bundle_id(path):
    for p in (os.path.join(path, "Info.plist"), os.path.join(path, "Contents", "Info.plist")):
        try:
            with open(p, "rb") as f:
                return plistlib.load(f).get("CFBundleIdentifier")
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
    return None


def subst_root(p, root):
    return p.replace("__TESTROOT__", root)


def targets_of(d):
    if "TestConfigurations" in d:
        return [t for c in d["TestConfigurations"] for t in c.get("TestTargets") or []]
    return [v for k, v in d.items() if k != "__xctestrun_metadata__" and isinstance(v, dict)]


def products(all_targets, root, host_of):
    """every product path (Xcode's __TESTROOT__ form) of every target, sorted"""
    out = set()
    for t in all_targets:
        for p in t.get("DependentProductPaths") or []:
            out.add(p)
        for k in ("TestHostPath", "UITargetAppPath"):
            v = t.get(k)
            if v and v.startswith("__TESTROOT__"):
                out.add(v)
        b = t.get("TestBundlePath") or ""
        if b.startswith("__TESTHOST__") and t.get("TestHostPath", "").startswith("__TESTROOT__"):
            out.add(b.replace("__TESTHOST__", t["TestHostPath"]))
        elif b.startswith("__TESTROOT__"):
            out.add(b)
    return sorted(out)


def built_products(root):
    """what build-for-testing built, in Xcode's __TESTROOT__ form, sorted: apps, their PlugIns' test bundles, logic
    test bundles"""
    out = []
    for sub in sorted(os.listdir(root)):
        d = os.path.join(root, sub)
        if not os.path.isdir(d) or sub.startswith("."):
            continue
        for n in sorted(os.listdir(d)):
            if n.endswith(".app"):
                out.append("__TESTROOT__/%s/%s" % (sub, n))
                pl = os.path.join(d, n, "PlugIns")
                for x in sorted(os.listdir(pl)) if os.path.isdir(pl) else []:
                    if x.endswith(".xctest"):
                        out.append("__TESTROOT__/%s/%s/PlugIns/%s" % (sub, n, x))
            elif n.endswith(".xctest"):
                out.append("__TESTROOT__/%s/%s" % (sub, n))
    return sorted(out)


def identities_of(deps, root):
    """(bundle identifiers of the apps and test bundles but the UI runners, process names of the apps)"""
    ids, procs = set(), set()
    for p in deps:
        real = subst_root(p, root)
        name = os.path.basename(real)
        if name.endswith(".app"):
            procs.add(name[:-4])
            if not name.endswith("-Runner.app"):
                b = bundle_id(real)
                if b:
                    ids.add(b)
        elif name.endswith(".xctest"):
            b = bundle_id(real)
            if b:
                ids.add(b)
    return ids, procs


def rewrite(d, *, scheme, project_name, project_rel, plan=None, plan_default=False, root, runtime_root=None,
            coverage=False, deps=None, source_files=None, identities=None, toolchains=None):
    """d: Swift Build's .xctestrun (FormatVersion 2, or 1 for the other simulators' written by the stand-in);
    deps: every product of the build (built_products()); returns Xcode's dict"""
    deps = deps or products(targets_of(d), root, None)
    ids, procs = identities or identities_of(deps, root)
    mtc = (os.path.join(runtime_root, "usr/lib/libMainThreadChecker.dylib")
           if runtime_root and os.path.exists(os.path.join(runtime_root, "usr/lib/libMainThreadChecker.dylib")) else None)

    def target(t, order, v1):
        x = dict(t)
        kind = "ui" if (x.get("IsUITestBundle") or x.get("UITargetAppPath")) else \
               "hosted" if x.get("IsAppHostedTestBundle") or "__TESTHOST__" in (x.get("TestBundlePath") or "") and \
               not x.get("UITargetAppPath") else "logic"
        x["BlueprintProviderName"] = project_name
        x["BlueprintProviderRelativePath"] = project_rel
        x["BundleIdentifiersForCrashReportEmphasis"] = sorted(ids)
        if coverage:
            x["ClangProfileDataDirectoryPath"] = "__DERIVEDDATA__/Build/ProfileData"
        x.setdefault("CommandLineArguments", [])
        x.setdefault("DefaultTestExecutionTimeAllowance", 600)
        x["DependentProductPaths"] = deps
        x.setdefault("DiagnosticCollectionPolicy", 1)
        env = dict(XCODE_ENV)
        env.update(x.get("EnvironmentVariables") or {})
        x["EnvironmentVariables"] = env
        x.setdefault("IsMemoryTaggingAddressSanitizerEnabled", False)
        x.setdefault("PreferredScreenCaptureFormat", "screenRecording")
        x["ProcessNamesForCrashReportCollection"] = sorted(procs)
        x.setdefault("SystemAttachmentLifetime", "deleteOnSuccess")
        x.setdefault("UserAttachmentLifetime", "deleteOnSuccess")
        x.setdefault("TestLanguage", "")
        x.setdefault("TestRegion", "")
        x.setdefault("TestTimeoutsEnabled", False)
        x.setdefault("ToolchainsSettingValue", [])
        te = dict(x.get("TestingEnvironmentVariables") or {})
        plat = [p for p in (te.get("DYLD_FRAMEWORK_PATH") or "").split(":") if p and not p.endswith("/PackageFrameworks")]
        if plat:
            te["DYLD_FRAMEWORK_PATH"] = ":".join(plat)
        ins = [p for p in (te.get("DYLD_INSERT_LIBRARIES") or "").split(":") if p and p != "/usr/lib/libRPAC.dylib"]
        if mtc and mtc not in ins:
            ins.append(mtc)
        if kind != "ui":
            ins.append("/usr/lib/libRPAC.dylib")
            te["PERFC_SUPPRESS_SYSTEM_REPORTS"] = "1"
        te["DYLD_INSERT_LIBRARIES"] = ":".join(ins)
        if plan:
            te["XCODE_TEST_PLAN_NAME"] = plan
        x["TestingEnvironmentVariables"] = te
        for k in ("OnlyTestIdentifiers", "SkipTestIdentifiers"):   # (Xcode's sorted)
            if isinstance(x.get(k), list):
                x[k] = sorted(x[k])
        if kind == "ui":
            ue = {"APP_DISTRIBUTOR_ID_OVERRIDE": "com.apple.AppStore"}
            ue.update(x.get("UITargetAppEnvironmentVariables") or {})
            if plan:
                ue["XCODE_TEST_PLAN_NAME"] = plan
            x["UITargetAppEnvironmentVariables"] = ue
            x.setdefault("UITargetAppCommandLineArguments", [])
            x.setdefault("UITargetAppPerformanceAntipatternCheckerEnabled", True)
            x["IsUITestBundle"] = True
            x["IsXCTRunnerHostedTestBundle"] = True
            host = subst_root(x.get("TestHostPath") or "", root)
            b = bundle_id(host) if host else None
            if b:
                x["TestHostBundleIdentifier"] = b
        elif kind == "hosted":
            x["IsAppHostedTestBundle"] = True
        if v1:
            x["RunOrder"] = order
            x.setdefault("TestInteropMode", "complete")
        else:
            for k in V1_ONLY:
                x.pop(k, None)
        return x

    infos = coverage_infos(deps, root, d, source_files or {}, toolchains) if (plan or coverage) else None
    if plan:
        out = {"ContainerInfo": {"ContainerName": project_name, "SchemeName": scheme},
               "TestConfigurations": [], "TestPlan": {"IsDefault": bool(plan_default), "Name": plan},
               "__xctestrun_metadata__": {"FormatVersion": 2}}
        if infos is not None:
            out["CodeCoverageBuildableInfos"] = infos
        for c in d.get("TestConfigurations") or []:
            cc = {k: v for k, v in c.items() if k != "TestTargets"}
            cc["TestTargets"] = [target(t, i, False) for i, t in enumerate(c.get("TestTargets") or [])]
            out["TestConfigurations"].append(cc)
        return out
    md = {"ContainerInfo": {"ContainerName": project_name, "SchemeName": scheme}, "FormatVersion": 1}
    if coverage and infos is not None:
        md["CodeCoverageBuildableInfos"] = [dict({k: v for k, v in i.items() if k not in ("Architectures", "ProductPaths")},
                                                 Architecture=(i.get("Architectures") or ["arm64"])[0],
                                                 ProductPath=(i.get("ProductPaths") or [""])[0]) for i in infos]
    out = {"__xctestrun_metadata__": md}
    for i, t in enumerate(targets_of(d)):
        out[t["BlueprintName"]] = target(t, i, True)
    return out


def coverage_infos(deps, root, d, source_files, toolchains=None):
    """CodeCoverageBuildableInfos: each app and test bundle (not the UI runners), its executable and sources;
    IncludeInReport as the plan's coverage targets say (kept from what plan_extras() wrote)"""
    old = {i.get("Name"): i for i in d.get("CodeCoverageBuildableInfos") or []}
    out = []
    for p in deps:
        name = os.path.basename(p)
        if name.endswith("-Runner.app") or not name.endswith((".app", ".xctest")):
            continue
        stem = os.path.splitext(name)[0]
        info = {"Architectures": ["arm64"], "BuildableIdentifier": source_files.get(stem, {}).get("id", "") + ":primary",
                "IncludeInReport": old.get(name, {}).get("IncludeInReport", True), "IsStatic": False, "Name": name,
                "ProductPaths": ["%s/%s" % (p, stem)],
                "Toolchains": sorted(set(toolchains or []) | {"com.apple.dt.toolchain.XcodeDefault"})}
        files = sorted(source_files.get(stem, {}).get("files") or [])
        if len(files) > 1:
            common = os.path.commonpath(files) + "/"
            info["SourceFiles"] = [f[len(common):] for f in files]
            info["SourceFilesCommonPathPrefix"] = common
        else:
            info["SourceFiles"] = files
        out.append(info)
    return out


def file_name(scheme, sdk, version, arch="arm64", plan=None):
    return "%s_%s%s%s-%s.xctestrun" % (scheme, plan + "_" if plan else "", sdk, version, arch)
