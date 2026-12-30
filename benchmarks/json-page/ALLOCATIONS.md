# JSON page allocation diagnostic

This separate [#672](https://github.com/hvckfy/Rattle-Fang/issues/672) experiment
measures changes in the whole-process heap counters observed by Valgrind
Memcheck. It uses the same optimized Rattle executable, page encoders and
independent byte oracle as the timing benchmark. Its `alloc` command bypasses
the timing loop, latency vector, warmups and control pipe. Keep the two JSONL
files separate. Timing samples describe ordinary execution and carry no
allocation observation.

## Reproduce on a hosted runner

Use an ordinary GitHub-hosted Ubuntu 24.04 x86-64 runner with Valgrind
installed, Python 3.12, Bazel 9.3.1 and setup-rattle sources at
`3237c1496bb7566637d2bacf51c67d8c984d4e56`. Use the same reviewed checkout
and build as the timing run. The diagnostic applies the source markers in
`run.py` and also records hashes of the allocation driver, this document
and the format test. Supply the complete checkout, including Git metadata.

```sh
set -eu
cd benchmarks/json-page
python3 -I -B test_allocations.py
bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:json_page_profile
timeout --kill-after=15s 30m python3 -I -B allocations.py > "$RUNNER_TEMP/allocations.jsonl"
```

Reuse that exact build if the timing job already produced it. Run the jobs
sequentially. The driver accepts no arguments. It enforces 100 seconds per
Memcheck process and a 25-minute run budget. Keep the exit status, build and
proof identity, runner image, commit, Valgrind version and complete artifact.
The format test uses generated observations only.

## Calibration

The fixed plan covers zero, one and 100 records. Nonempty pages have plain and
escaped variants. Every cell runs a borrowed control, a copy control and the
five writer arms from `run.py`, each at **1, 5 and 13** documents. Each of the
105 processes receives the same executable path and argument widths.
For example, `alloc e B 100 005` selects five escaped 100-record pages
with the growing single buffer. The manifest includes the arm codes.

The fixture, a complete `nested` page and its retained copy are built once
per process. The borrowed control compares the retained bytes with that
reference. The copy control clones and drops a complete page on each
operation. Each writer creates a fresh page, compares every byte with
`nested` and drops the result. The driver checks the full argument receipt
and retained page on stdout against the independent Python oracle.

For each of allocation calls, frees and requested bytes, let `T(n)` be the
Memcheck total at count `n`. The two slopes must agree exactly.

```text
s = (T(5) - T(1)) / 4 = (T(13) - T(5)) / 8
fixed = T(1) - s
```

All slopes and intercepts must be nonnegative integers. Each writer's
intercept must match both controls for that cell. The borrowed slope must be
zero on all counters. The copy slopes must be one allocation, one free and
exactly the encoded byte length. Each writer must demonstrate balanced
positive allocation and free counts with at least the encoded length in
requested bytes. Differences that fail these requirements are unresolved.
Keep the failed run for diagnostics and leave those metrics unavailable.

## Raw evidence and limits

- Require one `allocation_manifest`, 105 distinct `allocation_raw` rows,
  35 `allocation_delta` rows, a final `allocation_complete`, unchanged source
  and executable identity, and successful process exit. A refused, interrupted
  or incomplete run supplies no comparative result.
- Each raw row records the fixed-width arguments, cell, document count,
  encoded length and SHA-256, three process totals and original heap and
  error summaries. The delta rows retain both interval differences,
  inferred fixed overhead and per-document slopes. Recompute the differences
  from raw rows before reporting them.
- These are marginal counters visible to this Memcheck build. Reallocation
  accounting follows the tool. They do not measure physical memory, peak
  live bytes, allocator metadata, retained capacity or unobserved allocation
  mechanisms. Three counts test consistency on this workload. They cannot
  prove attribution to a particular call site or generalize to other
  compilers or allocators. No service latency or throughput inference
  should use execution under Valgrind.
