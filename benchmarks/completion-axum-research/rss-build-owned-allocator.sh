#!/usr/bin/env bash
# Research-only exact original U and separate post-scope allocator O3 fixture.
set -euo pipefail
harness="$GITHUB_WORKSPACE/benchmarks/completion-axum-research"
output="$RUNNER_TEMP/comparison-output"
binaries="$RUNNER_TEMP/comparison-bin"
test -s "$output/precision-client.json"
test "$RATTLE_COMMIT" = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
test "$(bazel --version)" = "bazel 9.3.1"
mkdir "$output/strict"
for label in base owned observed; do
    case "$label" in
      base) family=ordinary; revision="$BASE"; tree_hash="$BASE_TREE" ;;
      owned) family=owned; revision="$CANDIDATE"; tree_hash="$CANDIDATE_TREE" ;;
      observed) family=owned-allocator-postjoin; revision="$CANDIDATE"; tree_hash="$CANDIDATE_TREE" ;;
      *) exit 1 ;;
    esac
    key="$label"
    arm="$RUNNER_TEMP/comparison-strict-$key"
    tree="$arm/revision"
    scratch="$arm/strict-benchmarks"
    install_dir="$arm/install"
    target="$output/strict/$key"
    mkdir "$arm" "$target" "$install_dir"
    git worktree add --detach "$tree" "$revision"
    test "$(git -C "$tree" rev-parse HEAD)" = "$revision"
    test "$(git -C "$tree" rev-parse HEAD^{tree})" = "$tree_hash"
    fixture=(--fixture-kind "$family")
    if [[ "$family" = owned ]]; then
      fixture+=(--owned-fixture "$harness/owned_server.rt")
    elif [[ "$family" = owned-allocator-postjoin ]]; then
      fixture+=(--owned-fixture "$harness/owned_allocator_postjoin_server.rt")
    fi
    python3 -I -B "$harness/strict_build_inputs.py" prepare --repo "$tree" --scratch "$scratch" \
      --rattle "$RATTLE_WORKSPACE" --revision "$revision" --tree "$tree_hash" \
      --evidence "$target/source.json" "${fixture[@]}"
    cp "$scratch/BUILD.bazel" "$target/overlay.BUILD.bazel"
    cp "$scratch/MODULE.bazel" "$target/overlay.MODULE.bazel"
    cp "$scratch/fang_server.rt" "$target/overlay.fang_server.rt"
    cp "$scratch/.bazelversion" "$target/overlay.bazelversion"
    (
      cd "$scratch"
      test "$(cat .bazelversion)" = 9.3.1
      startup=(--batch "--output_base=$RUNNER_TEMP/comparison-bazel-$key")
      flags=(--override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false)
      download='--remote_download_regex=^bazel-out/[^/]+/bin/(fang_server([.]verdict)?|external/rattle[^/]*/rattle)$'
      bazel "${startup[@]}" build "${flags[@]}" --disk_cache="$HOME/.cache/rattle-proofs" \
        "$download" //:fang_server
      bazel "${startup[@]}" cquery "${flags[@]}" --output=files //:fang_server > "$target/cquery.txt"
      raw="$RUNNER_TEMP/comparison-raw/$key-graph.json"
      bazel "${startup[@]}" aquery "${flags[@]}" --output=jsonproto --include_commandline=true \
        --include_artifacts=true --include_param_files=true 'deps(//:fang_server)' > "$raw"
      python3 -I -B "$harness/strict_graph.py" --graph "$raw" --source "$target/source.json" \
        --report "$target/graph.json" --projection "$target/projection.json"
      exec_root="$(bazel "${startup[@]}" info "${flags[@]}" execution_root)"
      python3 -I -B "$harness/strict_build_inputs.py" bind-images --manifest "$target/source.json" \
        --repo "$tree" --scratch "$scratch" --rattle "$RATTLE_WORKSPACE" --exec-root "$exec_root" \
        --graph-report "$target/graph.json" --bin-dir "$install_dir" --evidence "$target/image.json"
      rm -- "$raw"
    ) 2>&1 | tee "$output/$key-build.log"
    install -m 755 "$install_dir/$revision" "$binaries/$key"
    python3 -I -B "$harness/check_native.py" --directory "$target" --binary "$binaries/$key" \
      --role "$family" --revision "$revision" --tree "$tree_hash" --record "$output/$key-native.json"
    test "$(git -C "$tree" rev-parse HEAD)" = "$revision"
    test -z "$(git -C "$tree" status --porcelain --untracked-files=all)"
done
(cd "$binaries" && sha256sum base owned observed client) \
  | tee "$output/fang-and-client-binaries.sha256"
