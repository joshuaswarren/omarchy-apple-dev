"""Xcode's build log from a Swift Build build, for the xcodebuild stand-in's console and result bundles.

Xcode builds with Swift Build and makes its build log from the build service's messages: one section per task,
titled with the task's execution description ("Link XCTestDemoTests (arm64)", "Compiling App.swift"), its command
("<rule info> (in target 'T' from project 'P')", then the command line Swift Build gives for display), what the task
printed, the diagnostics it emitted (as messages, and the notes also in its output), its metrics (a TaskMetrics
attachment), the file it works on (location), its result; a task's own tasks (the Swift driver's jobs, the build
description's tool queries) are its subsections. xcodebuild prints the same log as its build console.

sweetpad drives Swift Build through Swift Build's own swbuild, which prints those messages as JSON; swbuild-events (the
stand-in's SWEETPAD_SWBUILD) keeps them, each with the time it arrived:

    events = read_events(path)
    log = build_log(events, title, started, ended, ok)      # `xcresulttool get log --type build`'s shape
    text = console(log)                                      # what xcodebuild prints for the build
    issues(events)                                           # the build's errors and warnings (IssueSummary)
    failed_commands(events)                                  # "The following build commands failed:"

Only standard library modules are used.
"""
import json
import re

REFERENCE_DATE = 978307200   # 2001-01-01 (Swift Build's task metrics count microseconds from it)



_PLAIN = re.compile(r"^[A-Za-z0-9_$]+$")


def _q(tok):
    return tok if tok.startswith('"') or _PLAIN.match(tok) else '"%s"' % tok.replace('\\', '\\\\').replace('"', '\\"')


def apple_entitlements_text(text):
    """A product packaging task's "Entitlements:" dictionary as Apple's Foundation prints it (old-style plist: a key
    or string with anything but letters, digits, _ and $ quoted: "application-identifier" = "T.com.example.App";);
    swift-corelibs-foundation prints those bare"""
    if "Entitlements:" not in text:
        return text
    out = []
    inside = False
    for ln in text.split("\n"):
        st = ln.strip()
        if st == "Entitlements:":
            inside = True
        elif inside and st.startswith(("builtin-", "/")):
            inside = False
        if inside:
            m = re.match(r"^(\s*)([^\s=]+) = (.*?)(;?)$", ln)
            if m and not m.group(3).strip().startswith(("(", "{")):
                ln = "%s%s = %s%s" % (m.group(1), _q(m.group(2)), _q(m.group(3)), m.group(4))
            elif m:
                ln = "%s%s = %s%s" % (m.group(1), _q(m.group(2)), m.group(3), m.group(4))
            else:
                m = re.match(r"^(\s*)([^\s(){},;]+)(,?)$", ln)
                if m and st not in ("Entitlements:",):
                    ln = "%s%s%s" % (m.group(1), _q(m.group(2)), m.group(3))
        out.append(ln)
    return "\n".join(out)


def read_events(path):
    """the events swbuild-events wrote ([] when there are none)"""
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for ln in f:
                try:
                    ev = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    out.append(ev)
    except (OSError, TypeError):
        pass
    return out


# ------------------------------------------------------------------------------------------------ the build's tasks

# Xcode's own steps before it hands the build to the build service (its package graph, the build request, the
# project description): no build service message names them; their times are spread before the first task
XCODE_STEPS = [("Compute target dependency graph for package preparation", "ComputePackagePrebuildTargetDependencyGraph"),
               ("Prepare packages", None), ("Create build request", "CreateBuildRequest"),
               ("Send project description to build service", "SendProjectDescription"),
               ("Create build operation", "CreateBuildOperation")]

DIAG_KINDS = ("note", "warning", "error", "remark")


def _cap(s):
    return s[:1].upper() + s[1:]


def _section(title, start, end, details=None, domain="com.apple.dt.IDE.BuildLogSection"):
    sec = {"title": title, "startTime": round(start, 6), "duration": max(0.0, end - start), "result": "succeeded",
           "domainType": domain, "messages": [], "subsections": [], "attachments": []}
    if details is not None:
        sec["commandInvocationDetails"] = {"commandDetails": details, "emittedOutput": "", "exitCode": 0}
    return sec


def _note_text(d, suffix, depth=0):
    """a note as Swift Build's output stream carries it (Xcode appends it to the task's output): "note: message
    (in target ...)", its child notes below it, four spaces deeper each level, without the "note: " """
    head = ("    " * depth) + ("%s: " % d.get("kind", "note") if depth == 0 else "") + (d.get("message") or "")
    out = head + (suffix if depth == 0 else "") + "\n"
    for c in d.get("childDiagnostics") or []:
        out += _note_text(c, suffix, depth + 1)
    return out


def _path_location(d):
    loc = d.get("location") or {}
    if loc.get("locationType") == "path" and loc.get("path"):
        return {"path": loc["path"], "line": loc.get("line"), "column": loc.get("column")}
    return None


def message(d, category=None):
    """a diagnostic as a build log message (Xcode: title capitalized, its children as annotations; an error or
    warning's category is its issue type)"""
    kind = d.get("kind")
    typ = {"error": "error", "warning": "warning"}.get(kind, "notice")
    m = {"type": typ, "title": _cap(d.get("message") or ""), "shortTitle": _cap(d.get("message") or ""),
         "category": category or {"error": "Error", "warning": "Warning"}.get(typ, "Notice"),
         "annotations": [{"title": c.get("message") or ""} for c in d.get("childDiagnostics") or []]}
    loc = _path_location(d)
    if loc:
        m["location"] = dict(loc, time=d.get("_t"))
    return m


def build_log(events, title, started=None, ended=None, ok=True):
    """The build's activity log (module docstring)"""
    targets = {e.get("id"): e for e in events if e.get("kind") == "targetStarted"}
    secs, top, order = {}, [], []
    out_of = {}   # task id: [output text in order]
    times = [e["_t"] for e in events if "_t" in e]
    first = min(times) if times else (started or 0)
    started = started or first
    ended = ended or (max(times) if times else started)
    cats = {}

    def suffix(e):
        t = targets.get(e.get("targetID"))
        return " (in target '%s' from project '%s')" % (t.get("name"), t.get("projectName")) if t else ""

    for e in events:
        k = e.get("kind")
        if k == "taskStarted":
            details = e.get("ruleInfo", "") + suffix(e)
            if e.get("commandLineDisplayString"):
                details += "\n" + apple_entitlements_text(e["commandLineDisplayString"])
            at = e.get("_t", started)
            s = _section(e.get("executionDescription", ""), at, at, details)
            if e.get("interestingPath"):
                s["location"] = e["interestingPath"]
            s["_e"] = e
            secs[e.get("id")] = s
            out_of[e.get("id")] = []
            parent = secs.get(e.get("parentID"))
            (parent["subsections"] if parent else top).append(s)
            order.append(s)
        elif k == "taskOutput" and e.get("taskID") in out_of:
            out_of[e["taskID"]].append(e.get("data") or "")
        elif k in DIAG_KINDS:
            ctx = e.get("locationContext") or {}
            s = secs.get(ctx.get("taskID"))
            if s is None:
                continue   # (on no task: the build's own, in its messages below)
            if e.get("appendToOutputStream"):
                out_of[ctx["taskID"]].append(_note_text(e, suffix(s["_e"])))
            if k in ("error", "warning"):
                c = cats.get(ctx["taskID"])
                if c is None:
                    c = cats[ctx["taskID"]] = dia_categories(s["_e"].get("serializedDiagnosticsPaths") or [])
                s["messages"].append(message(e, issue_type(e, c)))
            else:
                s["messages"].append(message(e))
        elif k == "taskComplete" and e.get("id") in secs:
            s = secs[e["id"]]
            res = e.get("result")
            s["result"] = {"success": "succeeded", "failed": "failed", "cancelled": "cancelled"}.get(res, res or "succeeded")
            s["commandInvocationDetails"]["exitCode"] = 0 if res == "success" else 1
            m = e.get("metrics")
            if m and "wcStartTime" in m:
                s["startTime"] = round(m["wcStartTime"] / 1e6 + REFERENCE_DATE, 6)
                s["duration"] = m.get("wcDuration", 0) / 1e6
                data = {"utime": m.get("utime", m.get("wcDuration", 0)), "stime": m.get("stime", m.get("wcDuration", 0)),
                        "maxRSS": m.get("maxRSS", 0), "wcStartTime": m["wcStartTime"], "wcDuration": m.get("wcDuration", 0)}
                s["attachments"].append({"uniformTypeIdentifier": "com.apple.dt.ActivityLogSectionAttachment.TaskMetrics",
                                         "typeMajorVersion": 1, "typeMinorVersion": 0,
                                         "data": json.dumps(data, separators=(",", ":"))})
            else:
                s["duration"] = max(0.0, e.get("_t", s["startTime"]) - s["startTime"])
    for tid, s in secs.items():
        s["commandInvocationDetails"]["emittedOutput"] = "".join(out_of.get(tid) or [])
        s.pop("_e", None)
    # the build's own diagnostics (no task): the log's messages
    log_messages = [message(e) for e in events if e.get("kind") in DIAG_KINDS
                    and (e.get("locationContext") or {}).get("locationType") in (None, "global", "target")]
    pre = []
    t0 = min(started, first)
    step = (first - t0) / len(XCODE_STEPS) if first > t0 else 0.0
    for i, (ttl, details) in enumerate(XCODE_STEPS):
        at = t0 + i * step
        if details is None:
            pre.append(_section(ttl, at, at + step, None, "com.apple.dt.IDE.LogSection"))
        else:
            pre.append(_section(ttl, at, at + step, details))
    return {"title": title, "startTime": t0, "duration": max(0.0, ended - t0),
            "result": "succeeded" if ok else "failed", "domainType": "Xcode.IDEActivityLogDomainType.BuildLog",
            "messages": log_messages, "subsections": pre + top, "attachments": []}


def failed_commands(events):
    """the commands of the tasks that failed, as Xcode lists them after "The following build commands failed:"
    (rule info and target, in the order they failed)"""
    targets = {e.get("id"): e for e in events if e.get("kind") == "targetStarted"}
    started = {e.get("id"): e for e in events if e.get("kind") == "taskStarted"}
    out = []
    for e in events:
        if e.get("kind") == "taskComplete" and e.get("result") == "failed" and e.get("id") in started:
            s = started[e["id"]]
            t = targets.get(s.get("targetID"))
            out.append(s.get("ruleInfo", "") + (" (in target '%s' from project '%s')" % (t.get("name"), t.get("projectName"))
                                                if t else ""))
    return out


# ------------------------------------------------------------------------------------------------ issues

def issue_type(d, categories=None):
    """Xcode's issue type of an error or warning: the compiler's category (clang's "Semantic Issue", a Swift
    diagnostic group), else "Swift Compiler Error" / "Clang ..." by the file, else "Uncategorized" """
    sev = d.get("kind")
    kind = "Error" if sev == "error" else "Warning"
    comp = d.get("component") or {}
    if comp.get("categoryName"):
        return comp["categoryName"]
    loc = _path_location(d) or {}
    path = loc.get("path") or ""
    m = re.search(r"\s*\[#([A-Za-z0-9_]+)\]\s*$", d.get("message") or "")
    if m:
        return m.group(1)
    cat = (categories or {}).get((path, loc.get("line"), loc.get("column")))
    if cat:
        return cat
    if path.endswith(".swift"):
        return "Swift Compiler " + kind
    if re.search(r"\.(c|cc|cpp|cxx|m|mm|h|hpp)$", path):
        return "Clang Compiler " + kind
    return "Uncategorized"


def issues(events):
    """The build's errors and warnings as Xcode's IssueSummary: {"severity", "type", "message" (capitalized, its
    diagnostic group left out), "file", "line", "column" (1-based), "time"}"""
    started = {e.get("id"): e for e in events if e.get("kind") == "taskStarted"}
    out, cats = [], {}
    for d in events:
        if d.get("kind") not in ("error", "warning"):
            continue
        tid = (d.get("locationContext") or {}).get("taskID")
        if tid not in cats:
            cats[tid] = dia_categories((started.get(tid) or {}).get("serializedDiagnosticsPaths") or [])
        loc = _path_location(d) or {}
        msg = re.sub(r"\s*\[#[A-Za-z0-9_]+\]\s*$", "", d.get("message") or "")
        out.append({"severity": d["kind"], "type": issue_type(d, cats[tid]), "message": _cap(msg),
                    "file": loc.get("path"), "line": loc.get("line"), "column": loc.get("column"), "time": d.get("_t")})
    return out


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


def dia_categories(paths):
    """{(file, line, column): category} of serialized diagnostics files (a task's .dia): Xcode's issue type ("Semantic
    Issue" for clang, the diagnostic group of a Swift one: "NoUsage@https://..." -> "NoUsage")"""
    out = {}
    for path in paths:
        try:
            for d in read_dia(path):
                if d["category"]:
                    out[(d["file"], d["line"], d["column"])] = d["category"].split("@", 1)[0]
                    if "@" in d["category"]:
                        GROUP_URLS[d["category"].split("@", 1)[0]] = d["category"].split("@", 1)[1]
        except OSError:
            continue
    return out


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
