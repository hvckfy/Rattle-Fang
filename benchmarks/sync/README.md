# Measure sync operations

Open the [sync profile workflow](../../.github/workflows/sync-profile.yml) summary for the PR. It compares the optimized API against the exact base SHA and against the control in the same candidate binary. The first comparison includes shared changes such as string escaping and frame reuse. The second isolates the choice of API. For prepared reads the reference uses strict reset, while both candidate modes use controlled reads. These synthetic operations do not measure end-to-end application performance.

The workflow builds the base checkout with the same harness, substituting `legacy.rt` for the new API module. It runs all six orderings of the three arms, 512 operations per arm and order. The tables show medians and the range of paired percentage changes. The artifact includes raw samples, build logs, machine details and hashes.

| Case | One operation | Sizes | `base` | `fast` |
| --- | --- | --- | --- | --- |
| `json` | Encode and compare a page with two nested objects per record | 1, 100, 1,000 records | Compose finished containers | Write one preallocated document |
| `http` | Fetch and compare a response over a new loopback connection | 1 KiB, 64 KiB, 1 MiB | Append borrowed bytes | Transfer the same size vector |
| `pool` | Check out and release one idle session | 1 slot | Strict reset | Controlled lease, cache off |
| `prepared` | Lease, execute a parameterized SELECT, check the result and release | 1 slot | Controlled, cache off | Controlled, four cache slots |
| `decode` | Fetch and count six text fields totaling 320 bytes per row | 1, 100, 1,000 rows | Owned rows | Borrowed fields |
| `batch` | Insert a complete batch in a temporary table cleared on commit | 1, 10, 100 inserts | Explicit transaction, serial inserts | One implicit transaction and Sync |

## Runner setup

Use the [pinned Rattle toolchain](../../docs/STATUS.md#rattle-baseline), Bazel 9.3.1, Python 3 and Linux procfs. The four database cases need the [disposable PostgreSQL fixture](../../packages/fang-postgres/README.md) on 127.0.0.1 port 15432 with database and role `fang`. Never enable trust on a production server. To omit the database, pass `--case json --case http`.

```sh
cd benchmarks/sync
bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:sync_profile
python3 -I measure.py bazel-bin/sync_profile --pairs 4 --operations 512 > samples.jsonl
```

Keep the exact candidate and compiler SHAs, machine description, database version, command, run URL and raw JSON lines together. The two-arm command above alternates order and runs one process per arm with 16 warmups. Verify the process exit status before using any output. A failed operation or incomplete run invalidates the comparison.

## Read the results

- Throughput counts complete operations per second. P99 uses the nearest rank of the raw nanosecond samples. HTTP includes the Python client, connection setup and response check in elapsed time. All cases run serially.
- CPU uses the child process CPU clock across all its threads divided by operation count. An unresolved interval produces `null`. Peak RSS is the process high-water mark in KiB including startup, warmup and sample storage. Neither metric includes the database or Python.
- Run separately with `--allocations-only` only on a runner with Valgrind Memcheck and a visible allocator. Separate instrumented processes run 16 and 48 measured operations without storing per-operation timings. The difference in total allocations and allocated bytes divided by 32 estimates each cost per operation. Inspect both raw totals. Startup noise, pools, allocator internals and unrelated thread activity can distort these estimates. Missing counters or decreasing totals fail the run. Never compare instrumented timings with normal runs.
