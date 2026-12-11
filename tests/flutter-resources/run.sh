#!/usr/bin/env bash
# Checks where flutter/build.sh puts the Runner target's Copy Bundle Resources
# files. The block is extracted verbatim from build.sh and run on its own with
# a stand-in xcode_settings.py that lists the resources (the rest of the script
# needs Flutter and the darwin SDK). Xcode copies each resource to the bundle
# root and keeps only an X.lproj directory; keeping the project path instead
# made Runner/GoogleService-Info.plist a Runner/ directory in Runner.app, where
# step 4 then cannot put the Runner executable ("cp: -r not specified;
# omitting directory .../Runner.app/Runner").
#
# Rows (expected results written before the code):
#   1  root:      Runner/GoogleService-Info.plist -> Runner.app/GoogleService-Info.plist,
#                 and no Runner/ directory in the bundle
#   2  group:     Flutter/AppFrameworkInfo.plist -> Runner.app/AppFrameworkInfo.plist
#                 (where build.sh copies it again later), no Flutter/ directory
#   3  lproj:     Runner/ru.lproj/InfoPlist.strings -> Runner.app/ru.lproj/InfoPlist.strings
#   4  skipped:   storyboards and asset catalogs are not copied here; a listed
#                 file that is not there is skipped
#   5  executable: after the block, the step 4 copy of the Runner executable to
#                 Runner.app/Runner gives a file
# Mutants (each must fail its row; checked by hand when the test was written):
#   M1  the old "$bundle/$rel" destination -> rows 1, 2, 3 and 5
#   M2  drop the *.lproj case -> row 3
# usage: run.sh [path-to-flutter/build.sh]   default: ../../flutter/build.sh
set -uo pipefail
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
BUILD=${1:-$here/../../flutter/build.sh}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
fail=0
ok() { echo "ok   $*"; }
bad() { echo "FAIL $*"; fail=1; }

awk '/^resources=\$\(python3/,/^done <<<"\$resources"$/' "$BUILD" >"$tmp/resources.sh"
[ -s "$tmp/resources.sh" ] || { echo "FAIL no resources block in $BUILD"; exit 1; }

# The app: an ios/ tree with the files the stand-in lists.
app=$tmp/app bundle=$tmp/Payload/Runner.app
mkdir -p "$app/ios/Runner/ru.lproj" "$app/ios/Runner/Base.lproj" "$app/ios/Flutter" "$bundle" "$tmp/fake/tools"
echo plist >"$app/ios/Runner/GoogleService-Info.plist"
echo info >"$app/ios/Flutter/AppFrameworkInfo.plist"
echo strings >"$app/ios/Runner/ru.lproj/InfoPlist.strings"
echo board >"$app/ios/Runner/Base.lproj/Main.storyboard"
cat >"$tmp/fake/tools/xcode_settings.py" <<'PY'
print("\n".join(["Runner/Base.lproj/Main.storyboard", "Flutter/AppFrameworkInfo.plist", "Runner/Assets.xcassets",
                 "Runner/GoogleService-Info.plist", "Runner/ru.lproj/InfoPlist.strings", "Runner/Missing.json"]))
PY
here=$tmp/fake app=$app bundle=$bundle bash -c 'set -euo pipefail; source "$1"' _ "$tmp/resources.sh" ||
  bad "the block failed"

[ -f "$bundle/GoogleService-Info.plist" ] && [ ! -e "$bundle/Runner" ] && ok "row 1 root" ||
  bad "row 1 root: $(cd "$bundle" && find . | sort | tr '\n' ' ')"
[ -f "$bundle/AppFrameworkInfo.plist" ] && [ ! -e "$bundle/Flutter" ] && ok "row 2 group" ||
  bad "row 2 group: $(cd "$bundle" && find . | sort | tr '\n' ' ')"
[ "$(cat "$bundle/ru.lproj/InfoPlist.strings" 2>/dev/null)" = strings ] && ok "row 3 lproj" ||
  bad "row 3 lproj: $(cd "$bundle" && find . | sort | tr '\n' ' ')"
[ -z "$(cd "$bundle" && find . -name '*.storyboard' -o -name '*.xcassets' -o -name Missing.json)" ] &&
  ok "row 4 skipped" || bad "row 4 skipped: $(cd "$bundle" && find . | sort | tr '\n' ' ')"
echo exe >"$tmp/Runner"
cp "$tmp/Runner" "$bundle/Runner" 2>"$tmp/cp.err" && [ -f "$bundle/Runner" ] && ok "row 5 executable" ||
  bad "row 5 executable: $(cat "$tmp/cp.err")"

exit $fail
