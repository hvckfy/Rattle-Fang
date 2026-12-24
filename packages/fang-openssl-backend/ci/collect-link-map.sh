#!/usr/bin/env bash
# Collect only the exact retained live linker map, never Bazel's moving trash.
set -euo pipefail
umask 077
sandbox=${1:?sandbox}
destination=${2:?destination}
candidates=$(mktemp)
trap 'rm -f -- "$candidates"' EXIT

# Bazel asynchronously deletes entries beneath this exact top-level subtree.
# Run find synchronously so even a partial result with a failing exit status
# cannot be accepted by mapfile. Do not ignore races in any live sandbox.
(
    cd -- "$sandbox"
    find . -path './_moved_trash_dir' -prune -o -name fang-combined-link.map -type f -print0
) > "$candidates"
mapfile -d '' -t maps < "$candidates"
if [[ "${#maps[@]}" != 1 ]]; then
    printf 'Expected exactly one live linker map, found %s\n' "${#maps[@]}" >&2
    exit 1
fi
cp -- "$sandbox/${maps[0]#./}" "$destination"
test -s "$destination"
