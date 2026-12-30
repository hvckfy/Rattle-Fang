# Paired JsonQuoted page measurements

The [#672](https://github.com/hvckfy/Rattle-Fang/issues/672) profile compares
three ways to write the same synthetic pages. It requires the candidate Fang
checkout that exports `JsonQuoted` and `JsonBuffer::quoted`. The separate
`json_quoted_profile` executable uses the ordinary profile's fixture, baseline
encoder and checked timing loop. A Bazel action renames only the ordinary
entry point in a generated source and appends [quoted.rt](quoted.rt).

| Arm | Work for each timed document |
| --- | --- |
| `buffer` | Call the original `buffer` function with a normal capacity hint. |
| `reuse` | Copy seven previously validated and escaped values per row into a fresh buffer. |
| `prepare` | Create the seven owned quotes per row, copy them into a fresh buffer and drop the prepared page. |

Each row receives its own prepared values even for repeated text. Keys,
integer formatting and structural writes remain in every measured operation.
All three arms use a 1 MiB complete-document limit and the same initial
capacity hint of `2 + 1024 * rows` bytes. Each result must match the complete
nested writer's bytes. Independent Python receipts verify the same bytes
including control escapes, UTF-8 and signed extremes. The startup verifier
also checks the exact encoded size, the one-byte-short rejection and
malformed UTF-8. Prepared values built against the larger limit must obey
the destination budget.

## Hosted Ubuntu 24.04 x86-64

Use the approved setup-rattle checkout at
`3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1 and Python 3.12.
The following commands assume a fresh output directory and a clean GitHub
checkout. If the hosted wrapper already writes `inputs.txt` and checksums,
keep those files and run replay after the checksum step.

```sh
set -eu
cd benchmarks/json-page
git rev-parse HEAD > "$OUT/inputs.txt"
python3 -I -B test_quoted.py
bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:json_quoted_profile
sha256sum bazel-bin/json_quoted_profile > "$OUT/binary.sha256"
timeout --kill-after=15s 36m python3 -I -B quoted.py > "$OUT/samples.jsonl"
(cd "$OUT" && sha256sum samples.jsonl > samples.sha256)
python3 -I -B replay_quoted.py "$OUT" "$(git rev-parse HEAD)"
```

The driver accepts no benchmark arguments. It records the candidate commit,
JSON sources, common measurement helper, harness, executable digest and
runner metadata. The replay script checks the artifact against that revision,
including receipt bytes by digest, schedule, percentile ranks, CPU per
document and throughput. Keep the full JSONL and build identity. Require
successful exits, the final completion record and replay before comparing.

## Interpreting a pair

For each of 1 and 100 rows, plain and escaped, each of six groups runs all
three arms in one of the six possible orders. Compare each candidate with
`buffer` within the same `kind`, `rows` and `pair`. Every arm occupies each
position twice per cell. There are 12 byte receipts and 72 fresh-process
samples. Each sample has 16 warmups followed by 512 operations. Raw rows
retain all 36,864 operation times, process CPU, CPU per document, documents
per second, nearest-rank p99 and process peak RSS.

The `reuse` result applies only to unchanged field values whose preparation
has already been paid for. `prepare` includes the lifecycle of the temporary
quotes. Both still copy bytes into each new document. Process peak RSS
includes setup, the source fixture, reference page and any retained quotes.
It cannot isolate retained storage. The workload excludes database access,
HTTP, invalidation and production page lifetimes. Report paired spread per
cell and avoid extrapolating a service-level gain.
