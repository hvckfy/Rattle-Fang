# Manual batch diagnostics

Select `matrix=diagnostic` when dispatching the [benchmark workflow](../.github/workflows/benchmarks.yml) on an authorized ref. This uses the same pinned client and servers as the [comparison benchmark](../docs/benchmarks.md), including the proof-enabled `//:fang_server` build in `benchmarks`. Automatic runs use `routine`. The diagnostic job produces `fang-batch-diagnostics-<attempt>` with `diagnostic-results.json` and one directory per server process. Do not mix these samples with comparison tables.

## Matrix

Each condition runs twice per framework with fresh processes. Within a case the first repetition starts with Fang, the second with Gin and reversed variant order. Every process receives the same separate, untraced readiness and synchronized warm-up phases as the comparison benchmark; only `measurement.json` uses the selected variant.

- Baseline: both payloads × both connection modes × 64, 256 and 1024 clients; 4096 requests, synchronized release, client tracing enabled.
- At JSON/keep-alive/256 and JSON/new-TCP/1024, change one baseline setting at a time: 16384 requests instead of 4096; worker starts spread over 50 ms instead of synchronized; tracing off instead of on. Both probes preserve requests per connection across the volume comparison (16 and 1, respectively).

This bounds the matrix at 72 server processes. It includes a 64-client control without multiplying every variant across all cells. Results from either probe need not generalize to other cells. The stagger is a deterministic target offset of `50 ms × worker index / (clients − 1)` after release, not a guaranteed start time or fixed request rate. Its intentional delay counts toward batch elapsed.

## Reading the evidence

For each measurement, compare batch elapsed, individual successful request latencies, maximum latency and counts at or above 100 ms and 1 s. The raw `workers` array and each worker's `requests` array use zero-based indices for ordinals. Timeline values are nanosecond offsets from just before barrier release on the client's monotonic clock:

- `ready_ns` (normally negative) to `released_ns`: time at the ready barrier including wake-up scheduling. `started_ns` follows any intentional stagger. Worker setup before the barrier is not measured batch time.
- `start_ns` to `validated_ns`: the existing per-request latency. When a worker opens another socket, its `start_ns` is captured after the preceding connection's close, so this latency excludes that close. `dial_start_ns` to `dial_end_ns` isolates the actual new TCP dial within that latency and is absent on a reused connection.
- `exchange_start_ns` to `first_response_byte_ns`: request writing and waiting for the first response byte. `first_response_byte_ns` to `validated_ns` includes reading and validating response headers/body. These are client-observed intervals, not server execution time.
- `close_start_ns` to `close_end_ns`: client socket close on the last successful request on a connection, outside request latency. `completed_ns` marks the worker's return. Compare the last request, last worker and batch `elapsed_ns` to locate time not represented in percentiles. Gaps include scheduler and instrumentation time. Timelines describe successful requests; failed samples are not comparisons.

Inspect whether long intervals cluster at release, within requests, or after validation, and whether elapsed scales with request volume. Finite batches are not a steady-state load test. `trace_overhead_pairs` compares elapsed with and without worker tracing at matched settings; it excludes JSON encoding and is sensitive to run-to-run variance. The pair is not an overhead correction factor.

The server CPU tick delta and its elapsed window bracket the **entire client process**, including startup, barrier setup, aggregation and JSON output. That window is distinct from client batch time. Runner metadata identifies the CPU, affinity, kernel, image and revision. Before/after TCP counters cover the runner's shared network namespace during the client process window; they include unrelated traffic and are not per listener. Compare by field name and only when both values are available. Missing or unreadable fields are not zero. Neither client intervals nor these counters identify server code paths or establish a cause. Correctness checks still apply; no timing threshold gates the run.
