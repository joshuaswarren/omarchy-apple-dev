#!/usr/bin/env bash
# Offline check of AppleDouble handling for a Route B Xcode.app tree (install-toolchain.sh):
#   1. remove_appledouble, cut out of install-toolchain.sh: deletes only regular ._* files with the
#      AppleDouble magic, keeps decoys, symlinks and FIFOs, is quiet on a second run, and stops with
#      a clear message (no traceback) on a tree it cannot write.
#   2. The step 6 SDK loop skips a stray ._iPhoneOS.sdk file instead of writing into it.
# Run: bash tests/appledouble/check.sh
set -uo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
T=$(mktemp -d)
trap 'chmod -R u+rwx "$T" 2>/dev/null; rm -rf "$T"' EXIT
fail=0
ok() { echo "ok   $1"; }
bad() { echo "FAIL $1"; fail=1; }

sed -n '/^remove_appledouble() {$/,/^}$/p' "$ROOT/install-toolchain.sh" >"$T/fn.sh"
[ -s "$T/fn.sh" ] && ok "remove_appledouble extracted" || { bad "remove_appledouble extracted"; exit 1; }
# shellcheck disable=SC1091
. "$T/fn.sh"

ad() { printf '\000\005\026\007\000\002\000\000' >"$1"; }   # AppleDouble header start
A="$T/src/Xcode.app/Contents"
SDKS="$A/Developer/Platforms/iPhoneOS.platform/Developer/SDKs"
mkdir -p "$SDKS/iPhoneOS27.2.sdk"
ln -s iPhoneOS27.2.sdk "$SDKS/iPhoneOS.sdk"
ad "$A/._Info.plist"; ad "$SDKS/._iPhoneOS.sdk"; ad "$SDKS/iPhoneOS27.2.sdk/._SDKSettings.plist"
echo "not appledouble" >"$A/._decoy"
ln -s ._Info.plist "$A/._link"
mkfifo "$A/._fifo"

out=$(timeout 10 bash -c '. "$1"; remove_appledouble "$2"' _ "$T/fn.sh" "$T/src/Xcode.app" 2>&1); rc=$?
[ $rc -eq 0 ] && ok "runs (rc 0)" || bad "runs (rc $rc): $out"
case $out in *"Removed 3 AppleDouble"*) ok "reports 3 removed" ;; *) bad "reports 3 removed: $out" ;; esac
[ ! -e "$A/._Info.plist" ] && [ ! -e "$SDKS/._iPhoneOS.sdk" ] && [ ! -e "$SDKS/iPhoneOS27.2.sdk/._SDKSettings.plist" ] \
  && ok "AppleDouble files gone" || bad "AppleDouble files gone"
[ -f "$A/._decoy" ] && ok "decoy kept" || bad "decoy kept"
[ -L "$A/._link" ] && ok "symlink kept" || bad "symlink kept"
[ -p "$A/._fifo" ] && ok "FIFO kept, not opened" || bad "FIFO kept"
[ -L "$SDKS/iPhoneOS.sdk" ] && [ -d "$SDKS/iPhoneOS27.2.sdk" ] && ok "SDK and its symlink kept" || bad "SDK kept"
out=$(remove_appledouble "$T/src/Xcode.app" 2>&1)
[ -z "$out" ] && ok "second run quiet" || bad "second run quiet: $out"

if [ "$(id -u)" -ne 0 ]; then
  mkdir -p "$T/ro/Xcode.app/x"; ad "$T/ro/Xcode.app/x/._a"; chmod a-w "$T/ro/Xcode.app/x"
  out=$(remove_appledouble "$T/ro/Xcode.app" 2>&1); rc=$?
  [ $rc -ne 0 ] && ok "read-only tree: non-zero exit" || bad "read-only tree: non-zero exit"
  case $out in *Traceback*) bad "read-only tree: traceback" ;; *"COPYFILE_DISABLE=1"*) ok "read-only tree: clear message" ;; *) bad "read-only tree: message: $out" ;; esac
  mkdir -p "$T/nr/Xcode.app/x"; ad "$T/nr/Xcode.app/x/._a"; chmod a-r "$T/nr/Xcode.app/x"
  out=$(remove_appledouble "$T/nr/Xcode.app" 2>&1); rc=$?
  [ $rc -ne 0 ] && ok "unreadable subtree: non-zero exit" || bad "unreadable subtree: non-zero exit"
  case $out in *Traceback*) bad "unreadable subtree: traceback" ;; *"$T/nr/Xcode.app/x"*"COPYFILE_DISABLE=1"*) ok "unreadable subtree: names the directory" ;; *) bad "unreadable subtree: message: $out" ;; esac
fi

# The step 6 SDK loop, cut out of install-toolchain.sh, on a bundle that still holds ._iPhoneOS.sdk.
B="$T/bundle"; BS="$B/Developer/Platforms/iPhoneOS.platform/Developer/SDKs"
mkdir -p "$BS/iPhoneOS27.2.sdk"; ln -s iPhoneOS27.2.sdk "$BS/iPhoneOS.sdk"; ad "$BS/._iPhoneOS.sdk"
awk '/^# Linux has no .tapi., so swift-build/{on=1} on&&/^# The CopyStrings task/{exit} on' "$ROOT/install-toolchain.sh" >"$T/loop.py"
[ -s "$T/loop.py" ] && ok "SDK loop extracted" || { bad "SDK loop extracted"; exit 1; }
out=$(python3 -I - "$B" "$T/loop.py" 2>&1 <<'PY'
import json, os, plistlib, sys
bundle = sys.argv[1]
PLATFORMS = ["iPhoneOS.platform"]
exec(open(sys.argv[2]).read())
PY
); rc=$?
[ $rc -eq 0 ] && ok "SDK loop skips ._iPhoneOS.sdk" || bad "SDK loop skips ._iPhoneOS.sdk: $out"
[ -f "$BS/iPhoneOS27.2.sdk/SDKSettings.plist" ] && ok "real SDK still processed" || bad "real SDK still processed"

exit $fail
