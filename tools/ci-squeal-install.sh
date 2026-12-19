#!/usr/bin/env bash
# Unpack the pinned Squeal CLI for CI. Headless install: install.sh exits 1
# when no harness CLI is on the PATH, so CI uses the plugin bundle from the
# pinned source archive directly (same approach as darkhorse/remnic).
# Checksum first; all artifacts live under the per-run RUNNER_TEMP dir.
set -euo pipefail

: "${SQUEAL_PIN_SHA256:?set the pin in the workflow env}"
: "${RUNNER_TEMP:?}"
: "${GITHUB_RUN_ID:?}"

work="$RUNNER_TEMP/squeal-$GITHUB_RUN_ID"
mkdir -p "$work"
curl -fsSL -o "$work/squeal.tar.gz" \
  "https://github.com/hearsay-tools/squeal/archive/refs/tags/squeal--v0.1.812.tar.gz"
(cd "$work" && printf '%s *%s\n' "$SQUEAL_PIN_SHA256" squeal.tar.gz | sha256sum -c)
tar -xzf "$work/squeal.tar.gz" -C "$work"

squeal_dir="$work/squeal-squeal-v0.1.812"
node "$squeal_dir/plugins/claude-code/dist/cli/squeal.mjs" --version | grep -Fx "0.1.812"
echo "SQUEAL_DIR=$squeal_dir" >> "$GITHUB_ENV"
echo "SQUEAL_CLI=$squeal_dir/plugins/claude-code/dist/cli/squeal.mjs" >> "$GITHUB_ENV"
