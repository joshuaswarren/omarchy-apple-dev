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
    return re.sub(r"""([\s=$"'\\()&;|<>*?\[\]{}!#`~])""", r"\\\1", s) if s else "''"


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
    """{command key: (start, end)} of the commands build.db's last build ran, on the wall clock (llbuild keeps its own
    monotonic clock: placed so that the last command ended when build.db was last written)"""
    try:
        db = sqlite3.connect("file:%s?mode=ro" % db_path, uri=True)
        it = db.execute("select iteration from info").fetchone()[0]
        rows = db.execute("select k.key, r.start, r.end from rule_results r join key_names k on k.id = r.key_id "
                          "where r.built_at = ? and k.key like 'C%'", (it,)).fetchall()
        db.close()
    except (sqlite3.Error, TypeError):
        return {}
    rows = [(k[1:] if isinstance(k, str) else _text(k)[1:], s, e) for k, s, e in rows if s and e]
    if not rows:
        return {}
    shift = os.path.getmtime(db_path) - max(e for _, _, e in rows)
    return {k: (s + shift, e + shift) for k, s, e in rows}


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
        times = _llbuild_times(os.path.join(build_dir, "build.db"))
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
            if not when:
                continue   # did not run in this build (up to date)
            target = names.get(guid)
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
            sections.append({"title": _text(t[F_DESC]), "startTime": round(when[0], 3),
                             "duration": max(0.0, when[1] - when[0]), "result": "succeeded",
                             "domainType": "com.apple.dt.IDE.BuildLogSection",
                             "commandInvocationDetails": {"commandDetails": details, "emittedOutput": "", "exitCode": 0},
                             "messages": [], "subsections": []})
        sections.sort(key=lambda s: s["startTime"])
    log_messages = []
    for d in diagnostics or []:
        msg = message(d)
        path = _loc(d).get("path") or ""
        sec = next((s for s in sections if path and path in s["commandInvocationDetails"]["commandDetails"]), None)
        if sec is not None:
            sec["messages"].append(msg)
            if msg["type"] == "error":
                sec["result"] = "failed"
                sec["commandInvocationDetails"]["exitCode"] = 1
            sec["commandInvocationDetails"]["emittedOutput"] += diagnostic_line(d) + "\n"
        else:
            log_messages.append(msg)
    starts = [s["startTime"] for s in sections]
    t0 = started or (min(starts) if starts else None)
    t1 = ended or (max(s["startTime"] + s["duration"] for s in sections) if sections else t0)
    return {"title": title, "startTime": t0, "duration": max(0.0, (t1 or 0) - (t0 or 0)),
            "result": "succeeded" if ok else "failed", "domainType": "Xcode.IDEActivityLogDomainType.BuildLog",
            "messages": log_messages, "subsections": sections}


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


def issue(d):
    """A diagnostic as a build issue (Xcode's IssueSummary: errors and warnings): {"severity" (error / warning),
    "type" (the diagnostic group, else "Swift Compiler Error" / "Clang ..." for a source file), "message"
    (capitalized, as Xcode shows it), "file", "line", "column" (1-based)}; None for notes"""
    sev, msg, group = _parts(d)
    if sev not in ("error", "warning"):
        return None
    loc = _loc(d)
    path = loc.get("path")
    kind = "Error" if sev == "error" else "Warning"
    if group:
        typ = group
    elif path and path.endswith(".swift"):
        typ = "Swift Compiler " + kind
    elif path and re.search(r"\.(c|cc|cpp|cxx|m|mm|h|hpp)$", path):
        typ = "Clang Compiler " + kind   # Xcode's "Semantic Issue", "Lexical or Preprocessor Issue": not known here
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


def diagnostic_line(d):
    loc = _loc(d)
    head = "%s:%s:%s: " % (loc["path"], loc.get("line", 0), loc.get("column", 0)) if loc.get("path") else ""
    return "%s%s: %s" % (head, d.get("severity") or "note", d.get("message") or "")
