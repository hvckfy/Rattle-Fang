#!/usr/bin/env bash
set -euo pipefail

base=${1:?expected base SHA}
head=${2:?expected head SHA}
scratch=$(mktemp -d "$RUNNER_TEMP/ci-classifier.XXXXXX")
trap 'rm -rf -- "$scratch"' EXIT

git show "$base:scripts/classify-ci-changes.py" > "$scratch/classifier.py"
GITHUB_OUTPUT="$scratch/outputs" python3 -I "$scratch/classifier.py" "$base" "$head"

# Do not pass through partial, duplicate, or malformed decisions.
if ! awk -F= '
    $0 !~ /^(exchange|consumer|baseline|benchmark)=(true|false)$/ || seen[$1]++ { invalid = 1 }
    END { exit (invalid || NR != 4) }
' "$scratch/outputs"; then
    echo "Invalid CI classifier outputs." >&2
    exit 1
fi

tee -a "$GITHUB_OUTPUT" < "$scratch/outputs"
echo 'evidence_policy=v1' >> "$GITHUB_OUTPUT"
