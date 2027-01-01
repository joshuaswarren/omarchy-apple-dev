#!/usr/bin/env bash
# Checks the App Intents step of flutter/build.sh for app extensions. The block
# is extracted verbatim from build.sh and run with the real
# tools/appintentsmeta.py on synthetic .appex bundles: a minimal Mach-O that
# does or does not load AppIntents.framework, and the const values of
# tests/appintentsmeta/min without its App Shortcuts provider (training needs
# Xcode's SiriSSUKitModel resources, which CI does not have).
#
# Rows (expected results written before the code):
#   1  intents:    an extension that loads AppIntents gets Metadata.appintents
#                  with its intents and version.json
#   2  no intents: an extension that does not load AppIntents gets none, and
#                  the step succeeds
#   3  no values:  an extension that loads AppIntents without const values
#                  stops the build
#   4  no exts:    an app without extensions skips the step
# Mutants (each must fail its row; checked by hand when the test was written):
#   M1  look only in <name>-t.build -> row 1
#   M2  drop --binary-file -> row 2
# usage: run.sh [path-to-flutter/build.sh]   default: ../../flutter/build.sh
set -uo pipefail
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
BUILD=${1:-$here/../../flutter/build.sh}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fail=0
ok() { echo "ok   $*"; }
bad() { echo "FAIL $*"; fail=1; }

awk '/^# Xcode.s ExtractAppIntentsMetadata/,/^fi$/' "$BUILD" >"$tmp/step.sh"
grep -q appintentsmeta.py "$tmp/step.sh" || { echo "FAIL no App Intents step in $BUILD"; exit 1; }

# mkext <root> <name> <framework the binary loads> <const values: yes|no>
mkext() {
  python3 - "$1" "$2" "$3" "$4" "$here/../appintentsmeta/min/IntentFixture.swiftconstvalues" <<'PY'
import json, plistlib, struct, sys
from pathlib import Path
root, name, framework, values, fixture = sys.argv[1:]
appex = Path(root, "Runner.app/PlugIns", name + ".appex")
appex.mkdir(parents=True)
plistlib.dump({"CFBundleIdentifier": "org.example.app." + name}, open(appex / "Info.plist", "wb"))
path = f"/System/Library/Frameworks/{framework}.framework/{framework}".encode() + b"\0"
path += b"\0" * (-len(path) % 8)
load = struct.pack("<6I", 0xC, 24 + len(path), 24, 0, 0, 0) + path  # LC_LOAD_DYLIB
header = struct.pack("<8I", 0xFEEDFACF, 0x0100000C, 0, 2, 1, len(load), 0, 0)  # arm64 MH_EXECUTE
(appex / name).write_bytes(header + load)
if values == "yes":
    text = Path(fixture).read_text()
    types = [t for t in json.loads(text) if not any("AppShortcutsProvider" in c for c in t.get("conformances", []))]
    out = Path(root, "ext/.build/out/Intermediates.noindex/RunnerExtensions.build/Release-iphoneos",
               name + "-p.build/Objects-normal/arm64")
    out.mkdir(parents=True)
    (out / f"{name}-primary.swiftconstvalues").write_text(json.dumps(types).replace("IntentFixture.", name + "."))
PY
}
step() { # <root> <exts>
  mkdir -p "$1/home"
  env -u SSU_RESOURCES HOME="$1/home" here="$here/../../flutter" bundle="$1/Runner.app" ext_pkg="$1/ext" \
    ios_sdk="$1/no-sdk" exts="$2" bash -c 'set -euo pipefail; source "$1"' _ "$tmp/step.sh" >"$1/log" 2>&1
}

r=$tmp/a
mkext "$r" Buttons AppIntents yes
mkext "$r" Plain WidgetKit no
step "$r" "Buttons Plain" && rc=0 || rc=$?
meta=$r/Runner.app/PlugIns/Buttons.appex/Metadata.appintents
n=$(python3 -c 'import json, sys; print(len(json.load(open(sys.argv[1]))["actions"]))' "$meta/extract.actionsdata" 2>/dev/null || echo 0)
[ "$rc" = 0 ] && [ "$n" -gt 0 ] && [ -s "$meta/version.json" ] && ok "row 1 intents: $n" ||
  bad "row 1 intents (rc $rc): $(cat "$r/log")"
[ "$rc" = 0 ] && [ ! -e "$r/Runner.app/PlugIns/Plain.appex/Metadata.appintents" ] && ok "row 2 no intents" ||
  bad "row 2 no intents (rc $rc): $(cat "$r/log")"

r=$tmp/b
mkext "$r" Buttons AppIntents no
if step "$r" Buttons; then bad "row 3 no values: the step succeeded"
elif grep -q "no .swiftconstvalues for module Buttons" "$r/log"; then ok "row 3 no values"
else bad "row 3 no values: $(cat "$r/log")"; fi

r=$tmp/c
mkdir -p "$r/Runner.app"
step "$r" "" && [ ! -s "$r/log" ] && ok "row 4 no exts" || bad "row 4 no exts: $(cat "$r/log")"

exit $fail
