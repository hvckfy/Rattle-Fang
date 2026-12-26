#!/usr/bin/env bash
# Research-only exact positive gate; never a production PR event spoof.
set -euo pipefail
root="$RUNNER_TEMP/active-positive-head"
raw="$RUNNER_TEMP/active-positive-raw"
output="$RUNNER_TEMP/active-positive-output"
test ! -e "$root"
mkdir "$raw" "$output"
git -C "$GITHUB_WORKSPACE" worktree add --detach "$root" "$CANDIDATE"
phase=checkout-toolchain
phase_record() {
  local status="$1" code="$2"
  case "$phase" in checkout-toolchain|synthetic-envelope|finite-proof-graph|proof-build|native-test|native-log|proof-graph-query|proof-graph-check|exchange-test|focused-proof-receipt|proof-shutdown|proof-native-complete) ;; *) return 1 ;; esac
  case "$status" in running|failed|complete) ;; *) return 1 ;; esac
  [[ "$code" =~ ^[0-9]{1,3}$ ]] && (( code <= 255 )) || return 1
  printf '{"schema":1,"status":"%s","phase":"%s","exit_code":%s,"research_commit":"%s","head":"%s","base":"%s"}\n' \
    "$status" "$phase" "$code" "$GITHUB_SHA" "$CANDIDATE" "$BASE" > "$output/focused-phase.json.tmp" || return 1
  mv "$output/focused-phase.json.tmp" "$output/focused-phase.json" || return 1
}
finish_focused() {
  local status=$?
  trap - EXIT
  if (( status == 0 )); then
    [[ "$phase" == proof-native-complete ]] && phase_record complete 0 || exit 1
  else
    if ! phase_record failed "$status"; then echo "FOCUSED_PHASE_RECEIPT_WRITE_REFUSED" >&2; fi
  fi
  exit "$status"
}
trap finish_focused EXIT
phase_record running 0
cd "$root"
test "$(git rev-parse HEAD)" = "$CANDIDATE"
test "$(git rev-parse HEAD^{tree})" = "$CANDIDATE_TREE"
test "$(cat .bazelversion)" = 9.3.1
test "$(bazel --version)" = "bazel 9.3.1"
test "$RATTLE_COMMIT" = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
export FANG_PROOF_HEAD="$CANDIDATE" FANG_PROOF_BASE="$BASE"
# The candidate shard still accepts only PR/dispatch. Invoke
# its pinned fixture function with the exact owner-push active-notified
# 320-name synthetic roster, never a spoofed production event.
phase=synthetic-envelope
phase_record running 0
python3 -I "$GITHUB_WORKSPACE/benchmarks/completion-active-research/check_research_envelope.py" \
  --workspace "$root" --output "$output/synthetic-envelope.json"
phase=finite-proof-graph
phase_record running 0
python3 -I tests/readiness_identity/check_proofs.py --graph-fixtures
options=(--override_module="rattle=$RATTLE_WORKSPACE"
  --sandbox_default_allow_network=false --color=no --curses=no
  --disk_cache="$HOME/.cache/rattle-proofs")
download='--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|fang[.]tests[.]test-list)$'
phase=proof-build
phase_record running 0
bazel build "${options[@]}" "$download" //:fang //:protocol_test_harness 2>&1 | tee "$raw/candidate-build.log"
phase=native-test
phase_record running 0
bazel test "${options[@]}" "$download" --nocache_test_results --test_output=all //:protocol_test \
  2>&1 | tee "$raw/candidate-native.log"
phase=native-log
phase_record running 0
python3 -I tests/readiness_identity/check_proofs.py --native-log "$raw/candidate-native.log"
phase=proof-graph-query
phase_record running 0
bazel aquery "${options[@]}" --output=jsonproto --include_commandline=true \
  --include_artifacts=true --include_param_files=true 'deps(//:fang + //:protocol_test_harness)' \
  > "$raw/candidate-graph.json"
phase=proof-graph-check
phase_record running 0
python3 -I tests/readiness_identity/check_proofs.py --proof-graph "$raw/candidate-graph.json" \
  --proof-report "$output/candidate-graph.json"
rm -f "$raw/candidate-graph.json"
phase=exchange-test
phase_record running 0
bazel test "${options[@]}" "$download" --nocache_test_results --test_output=all //tests:exchange_loopback_test \
  2>&1 | tee "$raw/candidate-exchange.log"
phase=focused-proof-receipt
phase_record running 0
python3 -I "$GITHUB_WORKSPACE/benchmarks/completion-active-research/check_proof_receipt.py" \
  --workspace "$root" --head "$CANDIDATE" --build-log "$raw/candidate-build.log" \
  --native-log "$raw/candidate-native.log" --exchange-log "$raw/candidate-exchange.log" \
  --graph-receipt "$output/candidate-graph.json" --synthetic-envelope-receipt "$output/synthetic-envelope.json" \
  --output "$output/focused-proof-receipt.json"
git diff --exit-code HEAD -- .
# Preserve the original materialized positive receipt inputs for the
# independent cross-job aggregate. The raw action graph stays private.
cp "$raw/candidate-build.log" "$raw/candidate-native.log" "$raw/candidate-exchange.log" "$output/"
cp bazel-bin/fang.tests.test-list "$output/candidate-test-list.txt"
cp bazel-bin/protocol_test_harness.verdict "$output/candidate-verdict.elf"
cp bazel-bin/protocol_test_harness "$output/candidate-published.elf"
phase=proof-shutdown
phase_record running 0
bazel shutdown
phase=proof-native-complete
