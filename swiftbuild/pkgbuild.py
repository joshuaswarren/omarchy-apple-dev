"""A Swift package built as Xcode builds it: SwiftPM's package PIF (PackagePIFBuilder, `swift package dump-pif`) fed
to Swift Build (swbuild), with the build parameters, tools and environment sweetpad gives an Xcode project.

sweetpad has no package mode, so its setup comes from a template: pkgtemplate/Template.xcodeproj is "built" with
sweetpad into the package's derived data, swbuild replaced by a recorder (record_swbuild()) that keeps sweetpad's
arguments and environment and builds nothing. Its build-parameters.json (arena, overrides, Tools under the same
derived data) and environment then drive the real swbuild (swbuild-events, so the build events become Xcode's log and
console) on the package's PIF, the configured targets in Xcode's scheme order: the package's library products, then
its test products by name.

    build(pkg_dir, derived_data, destination, sweetpad, env, events, settings=(), configuration="Debug") -> rc
    products(derived_data, configuration, sdk) -> the products dir (Build/Products/<Configuration>-<sdk>)
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
RECORDER = '''#!/usr/bin/env python3
import json, os, sys
json.dump({"argv": sys.argv[1:], "env": dict(os.environ)}, open(%r, "w"))
'''


def sweetpad_setup(sweetpad, dd, destination, env):
    """sweetpad's build of the template into dd with a recording swbuild: (its swbuild arguments, its environment)"""
    sp = os.path.join(dd, "Build", "Intermediates.noindex", "SweetPadPackage")
    tpl = os.path.join(sp, "template")
    shutil.rmtree(tpl, ignore_errors=True)
    shutil.copytree(os.path.join(HERE, "pkgtemplate"), tpl)
    rec = os.path.join(sp, "record-swbuild")
    out = os.path.join(sp, "sweetpad-swbuild.json")
    with open(rec, "w") as f:
        f.write(RECORDER % out)
    os.chmod(rec, 0o755)
    try:
        os.unlink(out)
    except OSError:
        pass
    e = dict(env, SWEETPAD_SWBUILD=rec)
    r = subprocess.run([sweetpad, "-o", "ndjson", "build", "--project", "Template.xcodeproj", "--scheme", "Template",
                        "--destination", destination, "--non-interactive", "--", "-derivedDataPath", dd],
                       cwd=tpl, env=e, capture_output=True, text=True)
    if not os.path.isfile(out):
        raise RuntimeError("sweetpad gave no build setup: %s" % (r.stdout.strip().splitlines() or [r.stderr.strip()])[-1])
    with open(out) as f:
        rec = json.load(f)
    return rec["argv"], rec["env"]


def package_pif(pkg_dir, out, env, dd=None):
    """SwiftPM's package PIF (the PackagePIFBuilder's objects, as Xcode builds a package from them). Its dependencies
    are checked out where Xcode keeps them: <derived data>/SourcePackages/checkouts (SwiftPM's scratch path), not the
    package's own .build"""
    scratch = ["--scratch-path", os.path.join(dd, "SourcePackages")] if dd else []
    r = subprocess.run(["swift", "package", "--package-path", pkg_dir] + scratch + ["dump-pif"], env=env,
                       capture_output=True)
    if r.returncode:
        raise RuntimeError("swift package dump-pif: %s" % r.stderr.decode(errors="replace").strip()[-400:])
    with open(out, "wb") as f:
        f.write(r.stdout)
    return json.loads(r.stdout)


def scheme_targets(pif, pkg_dir=None):
    """Xcode's package scheme as its build request lists it (Swift Build prints the target graph in reverse: library
    products first, then the test products): the test products, then the libraries, each in the package's order (its
    PIF project's: as declared; Xcode 27.2's graph for swift-snapshot-testing). Only the package's own products
    (pkg_dir: its folder): its dependencies' are built only as far as they are needed, as Xcode's "<Package>-Package"
    scheme builds them. Without pkg_dir: every package's, by name, last first."""
    mine, order = None, {}
    if pkg_dir:
        for o in pif:
            c = o.get("contents") or {}
            pdir = c.get("projectDirectory")   # (realpath("") is the cwd: only a named directory is the package's)
            if o.get("type") == "project" and pdir and os.path.realpath(pdir) == os.path.realpath(pkg_dir):
                mine = (mine or set()) | set(c.get("targets") or [])   # (its package and its aggregate project)
                for k, sgn in enumerate(c.get("targets") or []):
                    order.setdefault(sgn, (len(order), k))
    libs, tests = [], []
    for o in pif:
        c = o.get("contents") or {}
        if o.get("type") != "target" or not c.get("name", "").endswith("-product"):
            continue
        if mine is not None and o.get("signature") not in mine:
            continue
        name, ptype = c["name"], c.get("productTypeIdentifier") or ""
        if "dynamic" in name[:-len("-product")].lower() and name.lower().endswith("dynamic-product"):
            continue   # (the dynamic variant SwiftPM adds next to a library product)
        if name.endswith("PackageTests-product"):
            continue   # (SwiftPM's own all-tests product: not in Xcode's scheme)
        (tests if ptype == "com.apple.product-type.bundle.unit-test" else libs).append(
            (order.get(o.get("signature")), name, c["guid"]))
    if mine is not None:
        rank = lambda x: x[0] if x[0] is not None else (0, 0)
        return [g for _, _, g in sorted(tests, key=rank)] + [g for _, _, g in sorted(libs, key=rank)]
    return [g for _, _, g in sorted(tests, key=lambda x: x[1], reverse=True)] + \
        [g for _, _, g in sorted(libs, key=lambda x: x[1], reverse=True)]


def build(pkg_dir, dd, destination, sweetpad, env, events, settings=(), configuration="Debug"):
    pkg_dir, dd = os.path.abspath(pkg_dir), os.path.abspath(dd)
    argv, senv = sweetpad_setup(sweetpad, dd, destination, env)
    params_file = argv[argv.index("--buildParametersFile") + 1]
    req_file = argv[argv.index("--buildRequestFile") + 1]
    sp = os.path.join(dd, "Build", "Intermediates.noindex", "SweetPadPackage")
    pif_file = os.path.join(sp, "package.pif.json")
    pif = package_pif(pkg_dir, pif_file, env, dd)
    with open(req_file) as f:
        req = json.load(f)
    req["configuredTargets"] = [{"guid": g} for g in scheme_targets(pif, pkg_dir)]
    req["containerPath"] = pkg_dir
    req["schemeCommand"] = "launch"
    table = req.get("parameters", {}).setdefault("overrides", {}).setdefault("commandLine", {}).setdefault("table", {})
    for s in settings:   # (KEY=VALUE from the command line, as xcodebuild takes them)
        k, _, v = s.partition("=")
        table[k] = v
    with open(params_file) as f:
        params = json.load(f)
    params.setdefault("overrides", {}).setdefault("commandLine", {}).setdefault("table", {}).update(table)
    p_out, r_out = os.path.join(sp, "build-parameters.json"), os.path.join(sp, "build-request.json")
    with open(p_out, "w") as f:
        json.dump(params, f)
    with open(r_out, "w") as f:
        json.dump(req, f)
    e = dict(senv)
    real = env.get("X86SIM_SWBUILD_REAL") or os.path.join(os.path.dirname(os.path.realpath(sweetpad)),
                                                          "libexec", "sweetpad", "swbuild")
    e.update(X86SIM_SWBUILD_REAL=real, X86SIM_SWBUILD_EVENTS=events)
    for k in ("X86SIM_PROVISIONING_LOG", "XCODEBUILD_SWBUILD_EVENTS"):
        if env.get(k):
            e[k] = env[k]
    cmd = [os.path.join(HERE, "swbuild-events"), "build", "--configuration", configuration,
           "--buildParametersFile", p_out, "--buildRequestFile", r_out, pif_file]
    p = subprocess.run(cmd, cwd=pkg_dir, env=e, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    if p.returncode and p.stderr:
        sys.stderr.write(p.stderr.decode(errors="replace")[-2000:])
    return p.returncode


def products(dd, configuration, sdk):
    return os.path.join(dd, "Build", "Products", "%s-%s" % (configuration, sdk))
