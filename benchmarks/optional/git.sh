#!/usr/bin/env bash
# Keep the reference checkout and all Git objects inside this disposable runner.
set -euo pipefail
pin=4619a1422b8c93291a7da035fead59bb277fcddf
ref="$RUNNER_TEMP/forge-git"
git init -q "$ref"
git -C "$ref" fetch --no-tags --depth=1 https://github.com/hvckfy/RattleForge.git "$pin"
test "$(git -C "$ref" rev-parse FETCH_HEAD)" = "$pin"
sudo apt-get -qq update
sudo apt-get -qq install --no-install-recommends strace
git --version >> "$OUT/inputs.txt"
strace --version >> "$OUT/inputs.txt"
echo "$pin" >> "$OUT/inputs.txt"
timeout 70m python3 -I -B packages/rattle-git/bench/compare.py "$ref" \
    --raw "$OUT/pairs.csv" --rounds 2 --samples 100 > "$OUT/summary.csv"
test -s "$OUT/pairs.csv"
test -s "$OUT/summary.csv"
(cd "$OUT" && sha256sum pairs.csv summary.csv > samples.sha256)
