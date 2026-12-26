#!/usr/bin/env bash
# Research-only exact positive gate; never a production PR event spoof.
set -euo pipefail
root="$RUNNER_TEMP/active-positive-head"
raw="$RUNNER_TEMP/active-positive-raw"
output="$RUNNER_TEMP/active-positive-output"
test ! -e "$root"
mkdir "$raw" "$output"
case "$IMAGE_KIND" in
  canonical)
    head="$CANDIDATE"; base="$BASE"; tree="$CANDIDATE_TREE" ;;
  witness)
    head=2d7bc3de7eb81e03fade3a7998afd13b43477248
    base="$CANDIDATE"; tree=d83bc1f5531a5e7d379547b4949e7da602297a41 ;;
  *) exit 1 ;;
esac
phase=materialize-image
phase_record() {
  local status="$1" code="$2"
  case "$phase" in materialize-image|checkout-toolchain|synthetic-envelope|finite-proof-graph|proof-build|native-test|native-log|proof-graph-query|proof-graph-check|exchange-test|exchange-graph-query|focused-proof-receipt|proof-shutdown|proof-native-complete) ;; *) return 1 ;; esac
  case "$status" in running|failed|complete) ;; *) return 1 ;; esac
  [[ "$code" =~ ^[0-9]{1,3}$ ]] && (( code <= 255 )) || return 1
  printf '{"schema":1,"status":"%s","phase":"%s","exit_code":%s,"research_commit":"%s","head":"%s","base":"%s","kind":"%s"}\n' \
    "$status" "$phase" "$code" "$GITHUB_SHA" "$head" "$base" "$IMAGE_KIND" > "$output/focused-phase.json.tmp" || return 1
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
python3 -I -B "$GITHUB_WORKSPACE/benchmarks/completion-active-research/dual_image.py" \
  --kind "$IMAGE_KIND" --worktree "$root" --output "$output/image-projection.json"
phase=checkout-toolchain
phase_record running 0
cd "$root"
test "$(git rev-parse HEAD)" = "$head"
test "$(git rev-parse HEAD^{tree})" = "$tree"
test "$(cat .bazelversion)" = 9.3.1
test "$(bazel --version)" = "bazel 9.3.1"
test "$RATTLE_COMMIT" = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
test "$(git -C "$RATTLE_WORKSPACE/.." rev-parse HEAD)" = "$RATTLE_COMMIT"
test "$(sha256sum "$RATTLE_WORKSPACE/build/rattle" | cut -d' ' -f1)" = "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
export FANG_PROOF_HEAD="$head" FANG_PROOF_BASE="$base"
# The candidate shard still accepts only PR/dispatch. Invoke
# its pinned fixture function with the exact owner-push active-notified
# exact image-specific synthetic roster, never a spoofed production event.
phase=synthetic-envelope
phase_record running 0
python3 -I -B "$GITHUB_WORKSPACE/benchmarks/completion-active-research/check_research_envelope.py" \
  --workspace "$root" --kind "$IMAGE_KIND" --output "$output/synthetic-envelope.json"
phase=finite-proof-graph
phase_record running 0
python3 -I -B tests/readiness_identity/check_proofs.py --graph-fixtures
options=(--override_module="rattle=$RATTLE_WORKSPACE"
  --sandbox_default_allow_network=false --color=no --curses=no
  --disk_cache="$HOME/.cache/rattle-proofs")
download='--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|protocol_test_io_harness([.]verdict)?|protocol_test[.]sh|fang[.]tests[.]test-list)$'
phase=proof-build
phase_record running 0
bazel build "${options[@]}" "$download" //:fang //:protocol_test_harness //:protocol_test 2>&1 | tee "$raw/candidate-build.log"
phase=native-test
phase_record running 0
bazel test "${options[@]}" "$download" --nocache_test_results --test_output=all //:protocol_test \
  2>&1 | tee "$raw/candidate-native.log"
phase=native-log
phase_record running 0
python3 -I -B tests/readiness_identity/check_proofs.py --native-log "$raw/candidate-native.log"
phase=proof-graph-query
phase_record running 0
bazel aquery "${options[@]}" --output=jsonproto --include_commandline=true \
  --include_artifacts=true --include_param_files=true 'deps(//:fang + //:protocol_test_harness)' \
  > "$raw/candidate-graph.json"
phase=proof-graph-check
phase_record running 0
python3 -I -B tests/readiness_identity/check_proofs.py --proof-graph "$raw/candidate-graph.json" \
  --proof-report "$output/candidate-graph.json"
rm -f "$raw/candidate-graph.json"
phase=exchange-test
phase_record running 0
exchange_download='--remote_download_regex=^bazel-out/[^/]+/bin/(protocol_test_harness([.]verdict)?|protocol_test_io_harness([.]verdict)?|protocol_test[.]sh|fang[.]tests[.]test-list|tests/exchange_loopback([.]verdict|_test[.]sh)?|external/rattle[^/]*/rattle)$'
bazel test "${options[@]}" "$exchange_download" --nocache_test_results --test_output=all //tests:exchange_loopback_test \
  2>&1 | tee "$raw/candidate-exchange.log"
phase=exchange-graph-query
phase_record running 0
bazel aquery "${options[@]}" --output=jsonproto --include_commandline=true \
  --include_artifacts=true --include_param_files=true 'deps(//tests:exchange_loopback_test)' \
  > "$raw/exchange-graph.json"
phase=focused-proof-receipt
phase_record running 0
python3 -I -B "$GITHUB_WORKSPACE/benchmarks/completion-active-research/check_proof_receipt.py" \
  --workspace "$root" --head "$head" --kind "$IMAGE_KIND" --image-projection "$output/image-projection.json" \
  --build-log "$raw/candidate-build.log" \
  --native-log "$raw/candidate-native.log" --exchange-log "$raw/candidate-exchange.log" --exchange-graph "$raw/exchange-graph.json" \
  --graph-receipt "$output/candidate-graph.json" --synthetic-envelope-receipt "$output/synthetic-envelope.json" \
  --output "$output/focused-proof-receipt.json"
git diff --exit-code HEAD -- .
# The exact proof receipt has already retained all actual local native, wrapper and image inputs.
phase=proof-shutdown
phase_record running 0
bazel shutdown
phase=proof-native-complete
