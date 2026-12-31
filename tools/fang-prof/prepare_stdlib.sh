#!/usr/bin/env bash
# Populate this workspace's local action cache before building any Fang target.
# Only the two targets from proof-cache.yml share results across output bases.
set -euo pipefail

echo "Preparing Rattle standard library in $PWD"
bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false --disk_cache="${FANG_PROF_STDLIB_CACHE:?}" \
  "$@" @rattle//library/std @rattle//bazel:checked_linux_logic
