"""Private measurement test with the exact original rattle_test runfiles, native only.

The pinned Rattle runner is unchanged. Passing the same verified ELF as both
harness arguments makes an unsupported test ID fail, never succeed via another
binary. Original ordinary protocol_test and generated Rattle wrapper stay intact.
"""

_SCRIPT = r"""#!/bin/bash
set -euo pipefail
export LC_ALL=C
test -z "${FANG_ROUTER_CASE+x}${FANG_ROUTER_MODE+x}${FANG_ROUTER_DEPTH+x}${FANG_ROUTER_BENCH+x}${FANG_RADIX_WIRE+x}${FANG_RADIX_SETUP+x}${FANG_RADIX_COUNT+x}${FANG_RADIX_LAYOUT+x}${FANG_RADIX_SETUP_MODE+x}"
# Native gate executes every test on the configured primary; no timed mode.

# The original rattle_test's actual configured runfiles are the only inputs.
# Use its pinned runner and manifest, but disallow a distinct IO fallback.
test "${TEST_WORKSPACE:?}" = "_main"
cd "${TEST_SRCDIR:?}/$TEST_WORKSPACE"
runner=../rattle+/bazel/run_tests.sh
primary=routing_benchmark_harness
listing=fang.tests.test-list
test -x "$runner"
test -x "$primary"
test -s "$listing"
printf '%s  %s\n' 'cc9234934ca299099b11badacbebc1a77a7721613fcb1aeb4ab3246d301c4ec2' "$runner" | sha256sum --check --status -

# Keep every timed call on one allowed logical CPU, selected before measurement.
allowed=$(awk '$1 == "Cpus_allowed_list:" {print $2}' /proc/self/status)
[[ "$allowed" =~ ^[0-9]+(-[0-9]+)?(,[0-9]+(-[0-9]+)?)*$ ]]
cpu=${allowed%%,*}
cpu=${cpu%%-*}
taskset -pc "$cpu" "$$" >/dev/null
pinned=$(awk '$1 == "Cpus_allowed_list:" {print $2}' /proc/self/status)
test "$pinned" = "$cpu"
primary_sha=$(sha256sum "$primary" | cut -d' ' -f1)
listing_sha=$(sha256sum "$listing" | cut -d' ' -f1)
runner_sha=$(sha256sum "$runner" | cut -d' ' -f1)
printf 'ROUTER_EXEC %s %s %s %s %s %s primary-only 180\n' \
    "$TEST_WORKSPACE" "$allowed" "$pinned" "$primary_sha" "$listing_sha" "$runner_sha"
exec "$runner" "$primary" "$primary" "$listing" 180
"""

def _primary_impl(ctx):
    original = ctx.attr.original[DefaultInfo]
    script = ctx.actions.declare_file(ctx.label.name + ".sh")
    ctx.actions.write(script, _SCRIPT, is_executable = True)
    files = ctx.runfiles(files = [ctx.executable.original]).merge(original.default_runfiles)
    return [DefaultInfo(executable = script, runfiles = files)]

router_primary_test = rule(
    implementation = _primary_impl,
    attrs = {"original": attr.label(executable = True, cfg = "target", mandatory = True)},
    test = True,
)
