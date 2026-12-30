#!/usr/bin/env bash
# Keep the reference checkout and all Git objects inside this disposable runner.
set -euo pipefail
pin=4619a1422b8c93291a7da035fead59bb277fcddf
ref="$RUNNER_TEMP/forge-git"
git init -q "$ref"
git -C "$ref" fetch --no-tags --depth=1 https://github.com/hvckfy/RattleForge.git "$pin"
test "$(git -C "$ref" rev-parse FETCH_HEAD)" = "$pin"
git --version >> "$OUT/inputs.txt"
echo "$pin" >> "$OUT/inputs.txt"
if [[ $1 == git-http ]]; then
    timeout --kill-after=15s 40m python3 -IB packages/fang-git-http/bench/paired.py \
        "$ref" --pairs 4 > "$OUT/samples.jsonl"
    test -s "$OUT/samples.jsonl"
    (cd "$OUT" && sha256sum samples.jsonl > samples.sha256)
    exit 0
fi
sudo apt-get -qq update
sudo apt-get -qq install --no-install-recommends strace
strace --version >> "$OUT/inputs.txt"
python3 -IB packages/rattle-git/bench/test_bench_report.py
timeout 70m python3 -I -B packages/rattle-git/bench/compare.py "$ref" \
    --raw "$OUT/pairs.csv" --raw-json "$OUT/paired.json" --rounds 2 --samples 100 > "$OUT/summary.csv"
test -s "$OUT/pairs.csv"
test -s "$OUT/paired.json"
test -s "$OUT/summary.csv"
(cd "$OUT" && sha256sum pairs.csv paired.json summary.csv > samples.sha256)
