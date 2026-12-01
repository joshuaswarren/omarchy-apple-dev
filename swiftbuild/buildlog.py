"""Xcode's build log from a Swift Build build, for the xcodebuild stand-in's result bundles.

Xcode keeps the build in a result bundle as an activity log: one section per task that ran, titled as Xcode shows it
("Link XCTestDemoTests (arm64)", "Sign XCTestDemo.app"), with its command ("<rule info> (in target 'T' from project
'P')", the directory it ran in, the command line), its time and the diagnostics it emitted. sweetpad reports only a
task's kind and name, so this reads what Swift Build wrote for the build itself, in <build dir>/Intermediates.noindex/
XCBuildData: the build description's task-store.msgpack (every planned task: rule info, execution description, command
line, working directory, target) and llbuild's build.db (when each command ran, and in which build).

    log = build_log(xcbuilddata_dir, project, title, diagnostics, started, ended, ok)

returns the log in the shape `xcresulttool get log --type build` prints ({"title", "startTime", "duration",
"result", "domainType", "subsections": [...], "messages": [...]}), which x86sim test --build-log writes into the
result bundle. Swift Build's dynamic tasks (the Swift driver's per-file compile jobs) are not in the task store and
are left out. Only standard library modules are used.
"""
import glob
import json
import os
import re
import sqlite3
import struct


# ------------------------------------------------------------------------------------------------ Swift Build's MsgPack

def _unpack(b, i):
    """One value of Swift Build's MsgPack (SWBUtil/MsgPack.swift): standard MsgPack, except that 0xe0 XX is a UInt8"""
    c = b[i]
    i += 1
    if c <= 0x7f:
        return c, i
    if 0x80 <= c <= 0x8f:
        return _map(b, i, c & 15)
    if 0x90 <= c <= 0x9f:
        return _arr(b, i, c & 15)
    if 0xa0 <= c <= 0xbf:
        n = c & 31
        return b[i:i + n].decode("utf-8", "replace"), i + n
    if c == 0xe0:
        return b[i], i + 1
    if c > 0xe0:
        return c - 256, i
    if c == 0xc0:
        return None, i
    if c in (0xc2, 0xc3):
        return c == 0xc3, i
    if c in (0xc4, 0xc5, 0xc6, 0xd9, 0xda, 0xdb):
        w = {0xc4: 1, 0xc5: 2, 0xc6: 4, 0xd9: 1, 0xda: 2, 0xdb: 4}[c]
        n = int.from_bytes(b[i:i + w], "big")
        i += w
        v = bytes(b[i:i + n])
        return (v.decode("utf-8", "replace") if c >= 0xd9 else v), i + n
    if c == 0xca:
        return struct.unpack(">f", b[i:i + 4])[0], i + 4
    if c == 0xcb:
        return struct.unpack(">d", b[i:i + 8])[0], i + 8
    if c in (0xcc, 0xcd, 0xce, 0xcf, 0xd0, 0xd1, 0xd2, 0xd3):
        w = {0xcc: 1, 0xcd: 2, 0xce: 4, 0xcf: 8, 0xd0: 1, 0xd1: 2, 0xd2: 4, 0xd3: 8}[c]
        return int.from_bytes(b[i:i + w], "big", signed=c >= 0xd0), i + w
    if c in (0xdc, 0xdd):
        w = 2 if c == 0xdc else 4
        return _arr(b, i + w, int.from_bytes(b[i:i + w], "big"))
    if c in (0xde, 0xdf):
        w = 2 if c == 0xde else 4
        return _map(b, i + w, int.from_bytes(b[i:i + w], "big"))
    if c in (0xd4, 0xd5, 0xd6, 0xd7, 0xd8):
        n = {0xd4: 1, 0xd5: 2, 0xd6: 4, 0xd7: 8, 0xd8: 16}[c]
        return ("ext", b[i], bytes(b[i + 1:i + 1 + n])), i + 1 + n
    if c in (0xc7, 0xc8, 0xc9):
        w = {0xc7: 1, 0xc8: 2, 0xc9: 4}[c]
        n = int.from_bytes(b[i:i + w], "big")
        i += w
        return ("ext", b[i], bytes(b[i + 1:i + 1 + n])), i + 1 + n
    raise ValueError("MsgPack byte 0x%02x at %d" % (c, i - 1))


def _arr(b, i, n):
    out = []
    for _ in range(n):
        v, i = _unpack(b, i)
        out.append(v)
    return out, i


def _map(b, i, n):
    out = {}
    for _ in range(n):
        k, i = _unpack(b, i)
        v, i = _unpack(b, i)
        out[k if isinstance(k, (str, int, bytes)) else repr(k)] = v
    return out, i


def _text(v):
    return v.decode("utf-8", "replace") if isinstance(v, bytes) else "" if v is None else str(v)


# ------------------------------------------------------------------------------------------------ the build's tasks

# Task.serialize (SWBTaskExecution/Task.swift): an aggregate of 25 fields
F_TARGET, F_RULE, F_CMD, F_EXTRA, F_ENV, F_CWD, F_SHOWENV, F_DESC = 3, 4, 6, 7, 8, 9, 10, 11
F_SHOW, F_SHOWCMD = 20, 21


def _tasks(store):
    with open(store, "rb") as f:
        b = f.read()
    v, _ = _unpack(b, 0)
    if isinstance(v, list) and len(v) == 3 and isinstance(v[2], list) and v[2] and isinstance(v[2][0], list):
        v = v[2]   # FrozenTaskStore: [environment base keys, base values, tasks]
    return [t for t in v if isinstance(t, list) and len(t) == 25]


def _escape(s):
    """an argument as Xcode prints it in a command (backslash before shell metacharacters: "Compiling\\ A.swift",
    "--timestamp\\=none")"""
    return re.sub(r"""([\s=$"'\\()&;|<>*?\[\]{}!#`~])""", r"\\\1", s) if s else '""'


def _args(cmd):
    out = []
    for a in cmd or []:
        out.append(_text(a[1] if isinstance(a, list) and len(a) == 2 else a))
    return out


def _description(build_dir):
    """the build description of the last build: the .xcbuilddata whose manifest names commands of build.db's latest
    iteration (one per build request; the newest when unsure)"""
    descs = sorted(glob.glob(os.path.join(build_dir, "*.xcbuilddata")), key=os.path.getmtime, reverse=True)
    return descs[0] if descs else None


def _llbuild_times(db_path):
    """({command key: (start, end)} of the commands build.db's last build ran, [(start, end)] of the Swift driver's
    jobs it ran (dynamic tasks: their keys carry no file)), on the wall clock (llbuild keeps its own monotonic clock:
    placed so that the last command ended when build.db was last written)"""
    try:
        db = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        db.text_factory = bytes
        it = db.execute("select iteration from info").fetchone()[0]
        rows = db.execute("select k.key, r.start, r.end from rule_results r join key_names k on k.id = r.key_id "
                          "where r.built_at = ?", (it,)).fetchall()
        db.close()
    except (sqlite3.Error, TypeError):
        return {}, [], {}
    cmds = [(_text(k)[1:], s, e) for k, s, e in rows if k[:1] == b"C" and s and e]
    jobs = [(s, e) for k, s, e in rows if k[:1] == b"X" and b"swift-driver-job-execution" in k and s and e]
    if not cmds:
        return {}, [], {}
    shift = os.path.getmtime(db_path) - max(e for _, _, e in cmds)
    # the driver's planning of a module (Xcode's "Planning Swift module T (arm64)"): its key names the configured
    # target (guid) and the module's Objects-normal/<arch> directory
    plans = {}
    for k, s, e in rows:
        if k[:1] == b"X" and b"swift-driver-invocation" in k and s and e:
            g = re.search(rb"target-.+?-([0-9a-f]{64})-", k)
            a = re.search(rb"/Objects-normal/([A-Za-z0-9_]+)/", k)
            if g:
                plans[(g.group(1).decode(), a.group(1).decode() if a else "")] = (s + shift, e + shift)
    return ({k: (s + shift, e + shift) for k, s, e in cmds}, sorted((s + shift, e + shift) for s, e in jobs),
            plans)


def _section(title, start, end, details, location=None, subsections=()):
    sec = {"title": title, "startTime": round(start, 3), "duration": max(0.0, end - start), "result": "succeeded",
           "domainType": "com.apple.dt.IDE.BuildLogSection",
           "commandInvocationDetails": {"commandDetails": details, "emittedOutput": "", "exitCode": 0},
           "messages": [], "subsections": list(subsections)}
    if location:
        sec["location"] = location
    return sec


class _JobClock:
    """When a Swift driver job this build ran wrote `paths`: (start, end), end = the newest file's mtime inside the
    build, start = that of the driver job (build.db) that ended closest to it, each job used once; None when no file
    was written in this build"""

    def __init__(self, jobs, started, ended):
        self.jobs, self.used = jobs, set()
        self.lo, self.hi = (started or 0) - 1, (ended or 9e18) + 1

    def __call__(self, *paths):
        ts = [os.path.getmtime(p) for p in paths if os.path.exists(p)]
        ts = [t for t in ts if self.lo <= t <= self.hi]
        if not ts:
            return None
        end = max(ts)
        best = min(((abs(e - end), i) for i, (s, e) in enumerate(self.jobs) if i not in self.used), default=None)
        if best and best[0] < 2.0:
            self.used.add(best[1])
            return min(self.jobs[best[1]][0], end), end
        return end, end


def _explicit_modules(derived, intermediates, arch, when):
    """The explicitly built modules of this build, as Xcode logs them: "Compiling Clang module M" for each .pcm in
    SDKExplicitPrecompiledModules / ExplicitPrecompiledModules / SwiftExplicitPrecompiledModules, "Compiling Swift
    module M" for each .swiftmodule built from an interface"""
    out = []
    dirs = [os.path.join(derived, "SDKExplicitPrecompiledModules"),
            os.path.join(intermediates, "ExplicitPrecompiledModules"),
            os.path.join(intermediates, "SwiftExplicitPrecompiledModules")]
    for d in dirs:
        for path in sorted(glob.glob(os.path.join(d, "*.pcm")) + glob.glob(os.path.join(d, "*.swiftmodule"))):
            w = when(path)
            if not w:
                continue
            name = os.path.basename(path).rsplit("-", 1)[0]
            if path.endswith(".pcm"):
                out.append(_section("Compiling Clang module " + name, w[0], w[1],
                                    "SwiftExplicitDependencyGeneratePcm %s %s" % (arch, path)))
            else:
                out.append(_section("Compiling Swift module " + name, w[0], w[1],
                                    "SwiftExplicitDependencyCompileModuleFromInterface %s %s" % (arch, path)))
    return out, [d for d in dirs if os.path.isdir(d)]


def _swift_jobs(driver, when, project):
    """Xcode's sections for the Swift driver's jobs of one module ("Compiling A.swift" > "Compile A.swift", "Emitting
    module for T" > "Compile"), which Swift Build runs as dynamic tasks it does not keep: each source of the module's
    SwiftFileList whose object or serialized diagnostics this build wrote, timed by the driver job that ended then"""
    target, variant, arch, cwd, filelist = driver
    objdir = os.path.dirname(filelist)
    try:
        with open(filelist) as f:
            sources = [ln.strip().strip('"') for ln in f if ln.strip()]
    except OSError:
        return []
    out = []
    tin = " (in target '%s' from project '%s')" % (target, project)
    w = when(os.path.join(objdir, "%s-primary-emit-module.dia" % target),
             os.path.join(objdir, "%s.swiftmodule" % target))
    if w:
        out.append(_section("Emitting module for %s" % target, w[0], w[1],
                            "SwiftEmitModule %s %s %s%s" % (variant, arch, _escape("Emitting module for " + target), tin),
                            subsections=[_section("Compile", w[1], w[1], "SwiftCompile %s %s%s\n    cd %s\n    \n"
                                                  % (variant, arch, tin, cwd))]))
        out.append(_discovery("Emitting module for " + target, variant, arch, tin, w[1]))
    for src in sources:
        stem = os.path.splitext(os.path.basename(src))[0]
        w = when(os.path.join(objdir, stem + ".o"), os.path.join(objdir, stem + ".dia"))
        if not w:
            continue
        name = os.path.basename(src)
        inner = _section("Compile " + name, w[1], w[1], "SwiftCompile %s %s %s%s\n    cd %s\n    "
                         "builtin-SwiftPerFileCompile %s\n" % (variant, arch, src, tin, cwd, name),
                         src)
        out.append(_section("Compiling " + name, w[0], w[1], "SwiftCompile %s %s %s %s%s"
                            % (variant, arch, _escape("Compiling " + name), src, tin), subsections=[inner]))
        out.append(_discovery("Compiling " + name, variant, arch, tin, w[1]))
    return out


def _service_steps(desc, t0, t1):
    """The steps of Swift Build's build service before the first task, as Xcode logs them (the build service runs them
    in sweetpad too; their times are not kept: spread between the build's start and its first task): the target graph
    from the build description's target-graph.txt, the build description's signature and path"""
    steps = [("Compute target dependency graph for package preparation", "ComputePackagePrebuildTargetDependencyGraph"),
             ("Prepare packages", None), ("Create build request", "CreateBuildRequest"),
             ("Send project description to build service", "SendProjectDescription"),
             ("Create build operation", "CreateBuildOperation"), ("Compute target dependency graph", "ComputeTargetDependencyGraph"),
             ("Gather provisioning inputs", "GatherProvisioningInputs"), ("Create build description", "CreateBuildDescription")]
    try:
        with open(os.path.join(desc, "target-graph.txt")) as f:
            graph = [ln.rstrip("\n") for ln in f if ln.strip()]
    except OSError:
        graph = []
    out = []
    step = (t1 - t0) / len(steps) if t1 > t0 else 0.0
    for i, (title, details) in enumerate(steps):
        at = t0 + i * step
        if details is None:
            sec = _section(title, at, at + step, "")
            sec.pop("commandInvocationDetails")
            sec["domainType"] = "com.apple.dt.IDE.LogSection"
            out.append(sec)
            continue
        sec = _section(title, at, at + step, details)
        if details == "ComputeTargetDependencyGraph" and graph:
            body = "".join("    %s\n" % ln if ln.startswith("Target ") else "        %s\n" % ln for ln in graph[1:])
            sec["commandInvocationDetails"]["emittedOutput"] = \
                "note: Building targets in dependency order\nnote: %s\n%s" % (graph[0], body)
            sec["messages"] = [
                {"type": "notice", "title": "Building targets in dependency order",
                 "shortTitle": "Building targets in dependency order", "category": "Notice", "annotations": []},
                {"type": "notice", "title": graph[0], "shortTitle": graph[0], "category": "Notice",
                 "annotations": [{"title": ln} for ln in graph[1:] if ln.startswith("Target ")]}]
        if details == "CreateBuildDescription":
            sig = os.path.splitext(os.path.basename(desc))[0]
            sec["commandInvocationDetails"]["emittedOutput"] = \
                "Build description signature: %s\nBuild description path: %s\n" % (sig, desc)
        out.append(sec)
    return out


def _discovery(job, variant, arch, tin, at):
    """Swift Build's step after each driver job ("Discovering Swift tasks after 'Compiling A.swift'")"""
    return _section("Discovering Swift tasks after '%s'" % job, at, at,
                    "SwiftDriverJobDiscovery %s %s %s%s" % (variant, arch, job, tin))


def build_log(build_dir, project, title, diagnostics=(), started=None, ended=None, ok=True):
    """The build's activity log (module docstring). build_dir: <build dir>/Intermediates.noindex/XCBuildData;
    diagnostics: sweetpad's diagnostic events ({"severity", "message", "location": {"path", "line", "column"}}),
    put on the section of the task that names their file (else the log's own messages)."""
    desc = _description(build_dir)
    sections = []
    if desc and os.path.isfile(os.path.join(desc, "task-store.msgpack")):
        try:
            tasks = _tasks(os.path.join(desc, "task-store.msgpack"))
        except (OSError, ValueError, IndexError):
            tasks = []
        try:
            with open(os.path.join(desc, "manifest.json")) as f:
                commands = json.load(f).get("commands") or {}
        except (OSError, ValueError):
            commands = {}
        times, jobs, plans = _llbuild_times(os.path.join(build_dir, "build.db"))
        drivers = []
        by_rule = {}
        for key, c in commands.items():
            by_rule.setdefault(c.get("description"), []).append(key)
        # configured targets: serialized the first time a task names one, by index after that; named in the gates'
        # rule info ("target-<Name>-<guid>-...")
        names, guids = {}, []
        for t in tasks:
            for r in t[F_RULE] or []:
                m = re.match(r"target-(.+)-([0-9a-f]{64})-", _text(r))
                if m:
                    names.setdefault(m.group(2), m.group(1))
        for t in tasks:
            ref = t[F_TARGET]
            guid = None
            if isinstance(ref, list) and len(ref) == 2:
                if ref[0] == 0 and isinstance(ref[1], list) and ref[1]:
                    guid = _text(ref[1][0])
                    guids.append(guid)
                elif ref[0] == 1 and isinstance(ref[1], int) and ref[1] < len(guids):
                    guid = guids[ref[1]]
            if t[F_DESC] is None or not t[F_SHOW]:
                continue
            rule = [_text(r) for r in t[F_RULE] or []]
            keys = by_rule.get(" ".join(rule)) or []
            if len(keys) > 1 and guid:
                keys = [k for k in keys if guid in k] or keys
            when = next((times[k] for k in keys if k in times), None)
            target = names.get(guid)
            if rule[:1] == ["SwiftDriver Compilation"] and len(rule) >= 4:
                # its per-file jobs, by the files this build wrote (a failed compile's driver task has no result)
                fl = next((a[1:] for a in _args(t[F_CMD]) if a.startswith("@") and a.endswith(".SwiftFileList")), None)
                if fl:
                    drivers.append((target or rule[1], rule[2], rule[3], _text(t[F_CWD]), fl))
                plan = plans.get((guid, rule[3]))
                args = _args(t[F_CMD])
                if plan and "--" in args:
                    tin = " (in target '%s' from project '%s')" % (target or rule[1], project) if target else ""
                    sections.append(_section(
                        "Planning Swift module %s (%s)" % (rule[1], rule[3]), plan[0], plan[1],
                        "SwiftDriver %s%s\n    cd %s\n    builtin-SwiftDriver %s\n" % (
                            " ".join(_escape(r) for r in rule[1:]), tin, _text(t[F_CWD]),
                            " ".join(_escape(a) for a in args[args.index("--"):]))))
            if not when:
                continue   # did not run in this build (up to date)
            details = " ".join(_escape(r) for r in rule)
            if target:
                details += " (in target '%s' from project '%s')" % (target, project)
            details += "\n    cd %s\n" % _text(t[F_CWD])
            env = t[F_ENV]
            if t[F_SHOWENV] and isinstance(env, list) and len(env) == 2 and env[0] == 0:
                for k, v in zip(*env[1]):
                    details += "    export %s\\=%s\n" % (_text(k), _escape(_text(v)))
            extra = [_text(x) for x in t[F_EXTRA] or []]
            if extra:
                details += "    \n" + "".join("    %s\n" % x for x in extra) + "    \n"
            if t[F_SHOWCMD]:
                details += "    %s\n" % " ".join(_escape(a) for a in _args(t[F_CMD]))
            # a copy's section names the file it copied (Xcode 27.2: "Copy <dst> <src>" tasks, not CopySwiftLibs /
            # CopyPlistFile)
            loc = rule[2] if rule[:1] == ["Copy"] and len(rule) >= 3 else None
            sections.append(_section(_text(t[F_DESC]), when[0], when[1], details, loc))
        when = _JobClock(jobs, started, ended)
        intermediates = os.path.dirname(os.path.normpath(build_dir))
        mods, pruned = _explicit_modules(os.path.dirname(os.path.dirname(intermediates)), intermediates,
                                         drivers[0][2] if drivers else "arm64", when)
        sections += mods
        for d in drivers:
            sections += _swift_jobs(d, when, project)
        sections.sort(key=lambda s: s["startTime"])
        # Swift Build prunes the explicit module caches at the end of a build that used them
        if mods:
            last = max(s["startTime"] + s["duration"] for s in sections)
            sections += [_section("Prune stale explicit modules at " + d, last, last, "PruneExplicitPrecompiledModules " + d)
                         for d in pruned]
        first = sections[0]["startTime"] if sections else (started or 0)
        sections = _service_steps(desc, max(started or first, first - 1), first) + sections
    log_messages = []
    cats = dia_categories(os.path.dirname(os.path.normpath(build_dir)), started or 0) if diagnostics else {}
    printed = {}   # id(section): (section, [diagnostic text], [group])
    for d in diagnostics or []:
        msg = message(d)
        path = _loc(d).get("path") or ""
        base = os.path.basename(path)
        # its file's compile ("Compiling A.swift" or a batch "Compiling A.swift, B.swift"), else a task that names it
        sec = next((s for s in sections if path and s["title"].startswith("Compiling ")
                    and base in s["title"][len("Compiling "):].split(", ")
                    and path in (s.get("commandInvocationDetails") or {}).get("commandDetails", "")), None) or \
            next((s for s in sections if path and path in (s.get("commandInvocationDetails") or {}).get("commandDetails", "")), None)
        if sec is not None:
            # (Xcode: the message on the file's own "Compile A.swift", the compiler's text on the driver job)
            own = next((x for x in sec["subsections"] if x["title"] == "Compile " + base), sec)
            own["messages"].append(msg)
            if msg["type"] == "error":
                for x in [sec] + sec["subsections"]:
                    x["result"] = "failed"
                    x["commandInvocationDetails"]["exitCode"] = 1
            text, group = diagnostic_text(d, cats)
            entry = printed.setdefault(id(sec), (sec, [], []))
            entry[1].append(text)
            if group and group not in entry[2]:
                entry[2].append(group)
        else:
            log_messages.append(msg)
    for sec, texts, groups in printed.values():
        # the Swift compiler's output: each diagnostic with its source lines, a blank line between them, then one
        # link per diagnostic group named ("[#DeprecatedDeclaration]: <https://docs.swift.org/...>")
        links = ["[#%s]: <%s>" % (g, GROUP_URLS[g]) for g in groups if GROUP_URLS.get(g)]
        sec["commandInvocationDetails"]["emittedOutput"] += "\n\n".join(texts + (["\n".join(links)] if links else [])) + "\n"
    starts = [s["startTime"] for s in sections]
    t0 = started or (min(starts) if starts else None)
    t1 = ended or (max(s["startTime"] + s["duration"] for s in sections) if sections else t0)
    return {"title": title, "startTime": t0, "duration": max(0.0, (t1 or 0) - (t0 or 0)),
            "result": "succeeded" if ok else "failed", "domainType": "Xcode.IDEActivityLogDomainType.BuildLog",
            "messages": log_messages, "subsections": sections}


# ------------------------------------------------------------------------------------------------ serialized diagnostics

class _Bits:
    """LLVM's bitstream (llvm/Bitstream): what a .dia file is written in"""

    def __init__(self, data):
        self.d, self.pos = data, 0

    def read(self, n):
        v = 0
        for i in range(n):
            byte = self.d[self.pos >> 3]
            v |= ((byte >> (self.pos & 7)) & 1) << i
            self.pos += 1
        return v

    def vbr(self, n):
        v, shift = 0, 0
        while True:
            piece = self.read(n)
            v |= (piece & ((1 << (n - 1)) - 1)) << shift
            if not piece & (1 << (n - 1)):
                return v
            shift += n - 1

    def align32(self):
        self.pos = (self.pos + 31) & ~31

    def done(self):
        return self.pos >= len(self.d) * 8


def _abbrev(b):
    ops = []
    n = b.vbr(5)
    while len(ops) < n:
        if b.read(1):
            ops.append(("lit", b.vbr(8)))
            continue
        enc = b.read(3)
        if enc in (1, 2):
            ops.append(("fixed" if enc == 1 else "vbr", b.vbr(5)))
        else:
            ops.append({3: ("array", None), 4: ("char6", None), 5: ("blob", None)}[enc])
    return ops


def _scalar(b, op):
    kind, w = op
    if kind == "lit":
        return w
    if kind == "fixed":
        return b.read(w)
    if kind == "vbr":
        return b.vbr(w)
    if kind == "char6":
        return "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._"[b.read(6)]
    raise ValueError(kind)


def _record(b, ops):
    vals, blob, i = [], None, 0
    while i < len(ops):
        op = ops[i]
        if op[0] == "array":
            elt = ops[i + 1]
            vals += [_scalar(b, elt) for _ in range(b.vbr(6))]
            i += 2
            continue
        if op[0] == "blob":
            n = b.vbr(6)
            b.align32()
            start = b.pos >> 3
            blob = bytes(b.d[start:start + n])
            b.pos = (start + n) * 8
            b.align32()
        else:
            vals.append(_scalar(b, op))
        i += 1
    return vals[0], vals[1:], blob


def read_dia(path):
    """The diagnostics of a serialized diagnostics file (clang's / swift's -serialize-diagnostics; Swift Build keeps
    one per compile in Objects-normal/<arch>/*.dia): [{"file", "line", "column", "severity", "category", "flag",
    "message"}]. Records (clang/Frontend/SerializedDiagnostics.h): 2 diagnostic, 4 flag, 5 category, 6 file name."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"DIAG":
        return []
    b = _Bits(data[4:])
    info = {}   # BLOCKINFO: block id -> abbreviations
    files, cats, flags, out = {}, {}, {}, []
    sev_names = {0: "ignored", 1: "note", 2: "warning", 3: "error", 4: "fatal", 5: "remark"}

    def block(bid, width):
        abbrevs = list(info.get(bid, []))
        cur = None
        while not b.done():
            code = b.read(width)
            if code == 0:   # END_BLOCK
                b.align32()
                return
            if code == 1:   # ENTER_SUBBLOCK
                sub = b.vbr(8)
                w = b.vbr(4)
                b.align32()
                b.read(32)
                block(sub, w)
                continue
            if code == 2:   # DEFINE_ABBREV
                ab = _abbrev(b)
                (info.setdefault(cur, []) if bid == 0 else abbrevs).append(ab)
                continue
            if code == 3:   # UNABBREV_RECORD
                rc = b.vbr(6)
                vals = [b.vbr(6) for _ in range(b.vbr(6))]
                blob = None
            else:
                rc, vals, blob = _record(b, abbrevs[code - 4])
            if bid == 0:
                if rc == 1:   # SETBID
                    cur = vals[0]
                continue
            text = blob.decode("utf-8", "replace") if blob is not None else ""
            if rc == 6 and vals:
                files[vals[0]] = text
            elif rc == 5 and vals:
                cats[vals[0]] = text
            elif rc == 4 and vals:
                flags[vals[0]] = text
            elif rc == 2 and len(vals) >= 7:
                out.append({"file": vals[1], "line": vals[2], "column": vals[3],
                            "severity": sev_names.get(vals[0], "note"), "category": vals[5], "flag": vals[6],
                            "message": text})

    try:
        block(None, 2)
    except (IndexError, ValueError, KeyError):
        pass
    for d in out:
        d["file"] = files.get(d["file"], "")
        d["category"] = cats.get(d["category"], "")
        d["flag"] = flags.get(d["flag"], "")
    return out


GROUP_URLS = {}   # a Swift diagnostic group's documentation (its .dia category "Group@url")


def dia_categories(intermediates, since=0.0):
    """{(file, line, column): category} of the compiles' serialized diagnostics under the build's intermediates (the
    .dia files written since `since`): Xcode's issue type ("Semantic Issue" for clang, the diagnostic group of a
    Swift one: "NoUsage@https://..." -> "NoUsage")"""
    out = {}
    for path in glob.glob(os.path.join(intermediates, "**", "*.dia"), recursive=True):
        try:
            if os.path.getmtime(path) < since - 1:
                continue
            for d in read_dia(path):
                if d["category"]:
                    out[(d["file"], d["line"], d["column"])] = d["category"].split("@", 1)[0]
                    if "@" in d["category"]:
                        GROUP_URLS[d["category"].split("@", 1)[0]] = d["category"].split("@", 1)[1]
        except OSError:
            continue
    return out


# ------------------------------------------------------------------------------------------------ diagnostics

def _loc(d):
    """a diagnostic's location as {"path", "line", "column"}: sweetpad gives a dict or "path:line:column" """
    loc = d.get("location")
    if isinstance(loc, dict):
        return loc
    if isinstance(loc, str) and loc:
        m = re.match(r"^(.*?):(\d+)(?::(\d+))?$", loc)
        if m:
            return {"path": m.group(1), "line": int(m.group(2)), "column": int(m.group(3) or 0) or None}
        return {"path": loc}
    return {}


def _parts(d):
    """(severity, message without its diagnostic group, group): Swift's "... [#NoUsage]" names the group, which Xcode
    makes the issue type"""
    sev = (d.get("severity") or "note").lower()
    msg = d.get("message") or ""
    m = re.match(r"(.*?)\s*\[#([A-Za-z0-9_]+)\]\s*$", msg, re.S)
    group = None
    if m:
        msg, group = m.group(1), m.group(2)
    return sev, msg, group


def issue(d, categories=None):
    """A diagnostic as a build issue (Xcode's IssueSummary: errors and warnings): {"severity" (error / warning),
    "type" (the compiler's category from its .dia: Swift's diagnostic group, clang's "Semantic Issue"; else "Swift
    Compiler Error" / "Clang ..." for a source file), "message"
    (capitalized, as Xcode shows it), "file", "line", "column" (1-based)}; None for notes"""
    sev, msg, group = _parts(d)
    if sev not in ("error", "warning"):
        return None
    loc = _loc(d)
    path = loc.get("path")
    kind = "Error" if sev == "error" else "Warning"
    cat = (categories or {}).get((path, loc.get("line"), loc.get("column")))
    if group or cat:
        typ = group or cat
    elif path and path.endswith(".swift"):
        typ = "Swift Compiler " + kind
    elif path and re.search(r"\.(c|cc|cpp|cxx|m|mm|h|hpp)$", path):
        typ = "Clang Compiler " + kind   # without its .dia (Xcode: "Semantic Issue", "Lexical or Preprocessor Issue")
    else:
        typ = "Uncategorized"
    return {"severity": sev, "type": typ, "message": msg[:1].upper() + msg[1:], "file": path,
            "line": loc.get("line"), "column": loc.get("column"), "time": d.get("time")}


def message(d):
    sev, msg, _ = _parts(d)
    typ = {"error": "error", "warning": "warning"}.get(sev, "notice")
    m = {"type": typ, "title": msg[:1].upper() + msg[1:], "shortTitle": msg[:1].upper() + msg[1:],
         "category": {"error": "Error", "warning": "Warning"}.get(typ, "Notice"), "annotations": []}
    loc = _loc(d)
    if loc.get("path"):
        m["location"] = {"path": loc["path"], "line": loc.get("line"), "column": loc.get("column")}
    return m


def diagnostic_text(d, categories=None):
    """A diagnostic as the Swift compiler prints it (what Xcode shows in the compile's output): "path:line:col:
    severity: message [#Group]", the source lines around it (two before, two after, numbered to the width of the
    file's last line number) with the marker; and its group (the compile's output ends with the groups' links)"""
    loc = _loc(d)
    sev = d.get("severity") or "note"
    msg = d.get("message") or ""
    cat = (categories or {}).get((loc.get("path"), loc.get("line"), loc.get("column")))
    if cat and "[#" not in msg:
        msg += " [#%s]" % cat
    head = "%s:%s:%s: " % (loc["path"], loc.get("line", 0), loc.get("column", 0)) if loc.get("path") else ""
    out = "%s%s: %s" % (head, sev, msg)
    ln, col = loc.get("line"), loc.get("column")
    if loc.get("path", "").endswith(".swift") and ln:
        try:
            with open(loc["path"], errors="replace") as f:
                src = f.read().splitlines()
        except OSError:
            src = None
        if src:
            first, last = max(1, ln - 2), min(len(src), ln + 2)
            w = len(str(len(src)))
            rows = []
            for i in range(first, last + 1):
                rows.append("%*d | %s" % (w, i, src[i - 1]))
                if i == ln:
                    rows.append("%s | %s`- %s: %s" % (" " * w, " " * max(0, (col or 1) - 1), sev, msg))
            out += "\n" + "\n".join(rows)
    return out, cat


# ------------------------------------------------------------------------------------------------ the console

def console(log):
    """What xcodebuild prints for the build: each section of the log in order as its command ("<rule info> (in target
    ...)", cd, the command line) and its output, a blank line after each, then its subsections; a step without a
    command by its title ("Prepare packages")"""
    out = []

    def walk(n):
        c = n.get("commandInvocationDetails")
        if c is None:
            out.append("%s\n\n" % n.get("title", ""))
        elif n.get("subsections"):
            # (Xcode 27.2: a task with tasks of its own, such as a Swift driver job and its compile, or the build
            # description and its tool queries: its command, a blank line, its tasks, then its output (a compiler's
            # errors, the build description's signature and path) with the next task straight after it)
            d = c.get("commandDetails") or ""
            out.append((d if d.endswith("\n") else d + "\n") + "\n")
            for x in n["subsections"]:
                walk(x)
            o = c.get("emittedOutput") or ""
            out.append(o if not o or o.endswith("\n") else o + "\n")
            return
        else:
            d = c.get("commandDetails") or ""
            out.append(d if d.endswith("\n") else d + "\n")
            o = c.get("emittedOutput") or ""
            if o:
                out.append(o if o.endswith("\n") else o + "\n")
            out.append("\n")
        for x in n.get("subsections") or []:
            walk(x)
    for s in log.get("subsections") or []:
        walk(s)
    for m in log.get("messages") or []:   # diagnostics on no task
        loc = m.get("location") or {}
        head = "%s:%s:%s: " % (loc["path"], loc.get("line") or 0, loc.get("column") or 0) if loc.get("path") else ""
        out.append("%s%s: %s\n" % (head, m.get("type") if m.get("type") in ("error", "warning") else "note",
                                    m.get("title") or ""))
    return "".join(out)
