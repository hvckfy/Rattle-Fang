# Compare JSON empty-run quoting

This diagnostic follows [#672](https://github.com/hvckfy/Rattle-Fang/issues/672) and the [synthetic page comparison](../json-page/README.md) from [#678](https://github.com/hvckfy/Rattle-Fang/pull/678). B1 skips empty copies between adjacent string escapes and at the end of a string. It does not change validation, escape bytes, encoded document limits, public APIs or the earlier comparison. No performance gain is established before a reviewed paired measurement.

The baseline is [e0f09ea4](https://github.com/hvckfy/Rattle-Fang/commit/e0f09ea4fcf8defeb381da7b41ab57ed1f1b7fa6), which integrates the historical fixture. The adapter checks the exact baseline tree and the candidate's reviewed JSON source blob. Only that JSON file, this directory and the [ordinary page-pair profile workflow](../../.github/workflows/json-page-pair.yml) differ; any other tracked change is refused. Both copies of the original fixture and its timing helper stay byte-identical. The earlier [profile run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52443195416) remains evidence for its own revision, not this comparison or later master.

## Fixed paired workload

Measure the existing public `buffer` and `nested` arms, each on 0, 1 and 100 records of printable plain text or escaped valid UTF-8. The 0-record empty-array control is identical for both text profiles, so there are five distinct cells. The primary comparison is JsonBuffer at 100 escaped records; the nested writer shares its quote function and acts as a regression guard. The historical fixed-layout, growth and component panels are not repeated.

For each cell and public writer, run all six orders of two identical baseline processes and one candidate process. Every process is fresh, runs 16 warmups and exactly 512 measured checked page constructions, and uses the same inherited runner affinity. Alternate cell and public-writer order on alternating repeats. This is 180 timed samples (60 matched triples), 92,160 measured operations and 2,880 warmups. The two baseline observations form an interleaved A/A control; report each candidate against the geometric center of its two baseline observations and show the six paired ratios and their observed range per cell and writer. Do not treat individual requests as independent replicate comparisons.

Before timing, each binary runs the fixture's existing bounded-output verifier and emits the same two public writers in every cell. Check all 20 exact output receipts against the existing independent canonical-byte oracle. Equality, validation and disposal remain inside the measured operation, as in the original comparison; this is not isolated serializer instruction time or actual application throughput.

## Hosted setup (not yet run)

The [ordinary page-pair profile workflow](../../.github/workflows/json-page-pair.yml) runs only for pull requests changing this directory or its own workflow. It binds the exact candidate head and the fixed baseline commit/tree, rejects other tracked deltas, and records the reviewed source and dependency hashes. It accepts no arbitrary branch, path, executable or workload inputs. Results are eligible only after the applicable exact candidate project checks succeed.

Use the same pinned setup-rattle action as the original page profile: Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`, compiler SHA-256 `f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0`, Bazel 9.3.1, no swap setup or proof cache configuration. Checkout the exact candidate with its baseline Git objects and no persisted credentials. From the candidate checkout on the hosted runner, build the existing unchanged proof-enabled target in two separate fixed worktrees:

```sh
set -euo pipefail
git worktree add --detach "$RUNNER_TEMP/json-page-pair-base" \
  e0f09ea4fcf8defeb381da7b41ab57ed1f1b7fa6
python3 -I -B benchmarks/json-page/test_run.py
for root in "$PWD" "$RUNNER_TEMP/json-page-pair-base"; do
  (
    cd "$root/benchmarks/json-page"
    bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
      --sandbox_default_allow_network=false //:json_page_profile
  )
done
python3 -I -B benchmarks/json-page-pair/run.py > "$RUNNER_TEMP/json-page-pair-samples.jsonl"
```

The ordinary setup checks each command's exit status. Preserve existing proof settings and the native test roster. Require successful builds on both revisions, the applicable exact candidate tests, and both verifier results. The fixed adapter has a 30-minute measurement envelope and reuses the bounded sample timeout. The hosted job has finite setup/build and sampling deadlines: a 240-minute total ceiling, 100 minutes per build and 36 minutes for sampling. These are deadlines, not expected durations. Refuse incomplete or changing identities, altered source or executable bytes, affinity change, timeouts and unresolved accounting. If a separate setup needs a different tracked candidate tree, re-review the exact scope instead of weakening the fixed delta check.

The artifact `fang-json-page-pair-<run-id>-<attempt>` contains only `inputs.txt` (including actual CPU model and run/attempt), `binaries.sha256`, `samples.jsonl`, `samples.sha256` and `measurement-exit.txt` when available. The job checks the complete marker, exact identities, row counts and checksums; incomplete artifacts remain diagnostics only. Do not retain compiler or test output in that artifact; use the ordinary job step conclusions. Require the exact successful run, all 20 oracle rows, all 180 fixed samples, all 92,160 raw latency entries, complete marker and independent replay before reporting medians and paired ratios. Report CPU per checked document, P99 and operations/s; RSS is process high-water memory, not allocation traffic. No allocation counts are available. An interrupted or noisy comparison is not a win and no fixed-schema or actual Atuin runtime claim follows from it.
