#!/usr/bin/env bash
set -euo pipefail

log=$(mktemp)
trap 'rm -f -- "$log"' EXIT
if bazel build --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false \
    //:borrowed_capture >"$log" 2>&1; then
    echo "Fang accepted a handler borrowing non-static registration data" >&2
    exit 1
fi
cat "$log"
# A toolchain failure or a type error elsewhere is not evidence of rejection.
grep -A1 -Ex "error: (a lifetime may not live long enough|a borrowed value doesn't live long enough)" "$log" |
    grep -E -- '--> .*borrowed_capture\.rt:[0-9]+:[0-9]+' >/dev/null
