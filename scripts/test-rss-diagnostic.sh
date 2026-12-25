#!/usr/bin/env bash
# Test the RSS diagnostic of this checkout with the helpers of the exact commit that it pins.
# The current helpers may change, but the diagnostic must refuse any others.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
commit="$(sed -n 's/^HEAD="\([0-9a-f]\{40\}\)"$/\1/p' benchmarks/rss_diagnostic.py)"
[[ "$commit" =~ ^[0-9a-f]{40}$ ]]
harness="$(mktemp -d "${RUNNER_TEMP:-/tmp}/rss-tests.XXXXXX")"
# A separate repository keeps the history and the worktrees of this checkout unchanged.
git init --quiet "$harness"
git -C "$harness" fetch --quiet --no-tags --depth=1 "https://github.com/${GITHUB_REPOSITORY:-hvckfy/Rattle-Fang}" "$commit"
git -C "$harness" checkout --quiet --detach "$commit"
cp benchmarks/rss_diagnostic.py benchmarks/test_rss_diagnostic.py benchmarks/rss_ci.py "$harness/benchmarks/"
python3 -I "$harness/benchmarks/test_rss_diagnostic.py"
