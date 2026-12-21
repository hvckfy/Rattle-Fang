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

## Initial connection-tail observation

The separate diagnostic run [50655211587](https://github.com/hvckfy/Rattle-Fang/actions/runs/50655211587), on Fang commit `8663f8c1112f6605010d96d88e7a543448bd4b4d`, contains short 4,096-request batch observations, not comparative benchmark results. In `baseline-plaintext-keep-alive-1024-1-fang`, all 67 requests at or above one second also spent at least one second between `dial_start_ns` and `dial_end_ns`; the maximum dial interval among those requests was 1,008.55 ms. Their maximum exchange-start-to-first-byte interval was 4.03 ms. In `long-json-new-tcp-1024-2-fang`, all 42 requests at or above one second spent at least one second dialing; the maximum dial interval among them was 1,007.56 ms, and the maximum exchange-start-to-first-byte interval was 3.92 ms.

For those two samples, the shared network-namespace deltas for `ListenOverflows`, `ListenDrops`, and `TCPSynRetrans` were respectively 67/67/67 and 42/42/42. The untraced JSON/new-TCP/1024 samples also had deltas 39/39/39 and 41/41/38, but their missing per-request timelines do not support attributing individual tails to dialing. These aligned observations support connection-establishment delay associated with listener pressure and SYN retransmissions in the traced samples; they do not prove which listener overflowed or why, nor establish a general cause for earlier outliers.

The pinned [Rattle TCP implementation](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/third_party/rust/std/src/net/tcp.rt) requests a listen backlog of 128. This is separate from Fang's 1,024-entry application admission queue. The diagnostic artifact does not record runner `somaxconn` or the effective listener queue limit. Before considering a serving change, a follow-up hosted diagnostic should record those environment/configuration facts and measure accept drain, admission saturation, and worker handoff separately. Any backlog A/B must keep worker and application queue settings fixed, verify actual listener configuration, and compare repeated synchronized and staggered runs, long batches, dial tails, counters, errors, memory, and shutdown behavior. Do not change host sysctls or infer that a larger backlog is an improvement from these short batches.

## Stock listener observation

Select `matrix=listener` for a separate experiment. It does not change the listener, host sysctls or application queue. All cells use JSON over new loopback TCP connections, the same readiness, warm-up, validation and shutdown as the diagnostic matrix, and two fresh processes per framework per condition. Fang runs first in repetition one, Gin in repetition two.

| Clients | Requests | Worker release |
| ---: | ---: | --- |
| 64 | 4096 | Synchronized |
| 1024 | 4096 | Synchronized |
| 1024 | 4096 | Spread over 50 ms |
| 1024 | 16384 | Synchronized |

These 16 stock measurements enable client tracing and queue sampling. At 1024/4096 synchronized, eight more processes switch off only queue sampling or only client tracing. Compare each arm with stock within the same framework and repetition. All arms retain the static listener check. The differences include run-to-run variance, not just observer overhead.

`fang-listener-observations-<attempt>` contains `listener-results.json`, per-process server logs and raw client phase files. The process records identify the conditions, validated responses, errors, process exit codes and resource measurements. Metadata includes binary SHA-256 digests, build settings, runner context and revisions. Workload success does not imply usable queue data: inspect `listener.identity`, `listener.sampling.samples`, `stop_reason` and `truncated` for each process.

Before starting any benchmark server, `send_q_calibration` checks Send-Q on two disposable Python loopback listeners, one at a time, outside the timed phases. Each probe verifies its exact endpoint and socket descriptor inode. Requests of 64 and 256 must produce two distinct Send-Q values, each equal to `min(requested, net.core.somaxconn)`. An unavailable calibration suppresses benchmark listener readings but does not skip workload validation. `metadata.fang_requested_backlog` identifies the pinned stdlib source for the request of 128; it is neither an observed syscall argument nor a measured queue limit.

After warm-up, the harness checks that the calibrated namespace and `somaxconn` still match and that the server and observer network namespace identifiers agree. It requires a single IPv4 `ss` LISTEN row for the announced `127.0.0.1:port` and matches that row's socket inode to a descriptor under `/proc/<server-pid>/fd`. Without this match it does not collect listener readings. During the measurement client process, each accepted reading must match the verified endpoint and inode. Missing `ss`, unreadable state, unexpected output or changed identity stops sampling, not response validation.

Samples run sequentially with a 20 ms wait **after** each completed call, shortened only when the client deadline is nearer, up to 512 readings per client process. The sampler records start offsets from the harness's post-spawn monotonic timestamp, start-to-start gaps, command durations and observation window. It does not align its clock origin with the client's barrier, replay missed slots or retain a reading that ends after detected client exit. Sampling can miss transient peaks. `recv_q` is an observed count of pending accepts; `send_q` is the kernel-reported listener queue limit. Neither measures the SYN queue, application admission, accept rate or handoff. Read the sysctl values as configuration context and before/after TCP counters as namespace-wide observations, never listener-specific counts. No timing threshold or causal conclusion follows from this experiment.

## Fang listen backlog comparison

Select `matrix=backlog` in the hosted benchmark workflow. The comparison uses one proof-enabled Fang executable on one runner, with 64 workers, a 1,024-socket application queue, JSON over new loopback TCP connections, and 1,024 clients. Each pair starts fresh servers with the default backlog (128) and `--backlog=4096`; the second repetition reverses their order. Both arms run synchronized and 50 ms staggered starts at 4,096 and 16,384 requests. Neither arm changes any sysctl.

`backlog-results.json` records per-process `diagnostic.requested_backlog`, inode-matched `listener.identity.value.send_q`, kernel settings, traced latency tails, namespace-wide TCP counters before/after the client, response counts/errors, RSS, shutdown time and exit status. Each backlog process also records `shutdown` as `clean`, `harness-timeout/forced-kill`, `server-exited-nonzero`, `not-started`, or `started/unknown` when the server starts but the shutdown result cannot be observed. `shutdown_ms` retains the established duration field for all matrices, and for a forced kill includes the harness timeout rather than only server shutdown time. A backlog process that never starts has `shutdown_ms: null`. Only the backlog matrix continues after a failed process, so `backlog-results.json` retains both settings and all repetitions; the diagnostic and listener matrices still stop on the first failure. The comparison fails if calibration or identity is missing, Send-Q differs from `min(requested, somaxconn)`, or the host cap makes the two limits indistinguishable. Inspect raw dial timelines and missing counter reasons; shared-runner variability, finite batches and shared counters preclude a stable capacity or causal claim.

### First hosted comparison

The manual [backlog run 50701561021, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50701561021) used Fang commit `0a0e71d7919f8438f442dbc16a4bc7aa875cfa79`, pinned Rattle commit `3237c1496bb7566637d2bacf51c67d8c984d4e56`, and GitHub-hosted `ubuntu-24.04` (AMD EPYC 9V45). The proof-enabled Fang binary used 64 workers and a 1,024-socket application queue. All 16 processes completed their expected request counts without errors and exited cleanly. The 64/256 calibration measured both distinct Send-Q limits; `somaxconn` was 4096, and each server's inode-matched Send-Q equaled its requested limit (128 or 4096).

The table pairs each fresh 128-backlog process with its 4096-backlog process from the same request-count, stagger, and repetition cell. Rates are requests per second; tail counts are requests at or above 100 ms / 1 s.

| Requests | Stagger | Rep | Backlog 128: req/s | Backlog 128: tails | Backlog 4096: req/s | Backlog 4096: tails |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4,096 | 0 ms | 1 | 27,275 | 0 / 0 | 28,953 | 0 / 0 |
| 4,096 | 0 ms | 2 | 26,052 | 0 / 0 | 26,319 | 0 / 0 |
| 4,096 | 50 ms | 1 | 3,559 | 57 / 57 | 29,579 | 0 / 0 |
| 4,096 | 50 ms | 2 | 3,720 | 44 / 44 | 26,304 | 0 / 0 |
| 16,384 | 0 ms | 1 | 7,739 | 218 / 218 | 28,989 | 0 / 0 |
| 16,384 | 0 ms | 2 | 15,509 | 29 / 29 | 29,988 | 0 / 0 |
| 16,384 | 50 ms | 1 | 6,871 | 585 / 585 | 30,019 | 0 / 0 |
| 16,384 | 50 ms | 2 | 10,095 | 156 / 155 | 29,572 | 0 / 0 |

Both arms had no 100 ms tails in the two 4,096-request synchronized controls. In the other six paired cells, the 128 arm had 44–585 requests at or above 100 ms, while the 4096 arm had none. This single-run, counterbalanced result is consistent with the requested listen backlog affecting these finite batches under this workload and runner. It does not establish a stable throughput or capacity result or generalize to other workloads or hosts. Shared network-namespace TCP counters remain noncausal observations and are not used to attribute the result.

### Independent same-head replication

The independent [backlog run 50703336477, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50703336477) used the same Fang and Rattle commits, workflow, and `ubuntu-24.04` runner class as the first run; the runner reported an Intel Xeon 6975P-C. Proofs were enabled, and all 16 process records passed with the expected response counts, zero errors, clean exits, measured listener identities, untruncated sampling, and distinct calibrated Send-Q values of 128 and 4096 under `somaxconn=4096`.

| Requests | Stagger | Rep | Backlog 128: req/s | Backlog 128: tails ≥100 ms | Backlog 4096: req/s | Backlog 4096: tails ≥100 ms |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4,096 | 0 ms | 1 | 3,867 | 132 | 40,632 | 0 |
| 4,096 | 0 ms | 2 | 37,029 | 0 | 39,808 | 0 |
| 4,096 | 50 ms | 1 | 3,584 | 6 | 40,942 | 0 |
| 4,096 | 50 ms | 2 | 3,757 | 139 | 38,146 | 0 |
| 16,384 | 0 ms | 1 | 12,668 | 92 | 45,688 | 0 |
| 16,384 | 0 ms | 2 | 11,918 | 348 | 44,773 | 0 |
| 16,384 | 50 ms | 1 | 7,492 | 159 | 45,264 | 0 |
| 16,384 | 50 ms | 2 | 13,194 | 218 | 43,689 | 0 |

This replication again observed at least one 100 ms tail in every 128-backlog cell except one, and none in the 4096-backlog arm. However, the 128-backlog 4,096-request synchronized control varied sharply between repetitions (3,867 and 37,029 requests/s, with 132 and zero tails), demonstrating substantial run-to-run variation. Across both runs, this is repeated workload-specific evidence consistent with a backlog effect on connection-establishment tails, not proof of a universal causal mechanism, a stable throughput gain, or a capacity limit. Namespace-wide overflow, drop, and retransmission deltas are recorded as context only; they do not identify which listener caused an event.
