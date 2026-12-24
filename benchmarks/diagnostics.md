# Manual batch diagnostics

Select `matrix=diagnostic` when dispatching the [benchmark workflow](../.github/workflows/benchmarks.yml) on an authorized ref. This diagnostic uses the comparison benchmark's pinned client and the Fang/Gin arms, including the proof-enabled `//:fang_server` build in `benchmarks`. It is not the current four-framework routine matrix. The historical records below apply only to their linked exact revisions. Automatic runs use `routine`. The diagnostic job produces `fang-batch-diagnostics-<attempt>` with `diagnostic-results.json` and one directory per server process. Do not mix these samples with comparison tables.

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

Select `matrix=listener` for a separate experiment. It does not change the listener, host sysctls or connection slots. All cells use JSON over new loopback TCP connections, the same readiness, warm-up, validation and shutdown as the diagnostic matrix, and two fresh processes per framework per condition. Fang runs first in repetition one, Gin in repetition two.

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

## Verified stock listener run

The listener artifact from [run 50666949864, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50666949864) is verified against the GitHub artifact digest: the ZIP SHA-256 is `7e21ffe82b78919f951af26216c658f30016e7a3396794d9603d82ce43c9d1c4`, and the embedded and extracted `listener-results.json` SHA-256 is `461225cd82b467afdd9d9ca624cfd5f4dc8ee3fde532eed20b3291b902ae795d`. The 24 process records all passed with zero client errors and zero server exit codes. Listener identity was measured for all 24; queue readings were collected for 20. The other four explicitly disabled queue sampling, rather than losing listener identity.

Calibration passed at requested backlogs 64 and 256, with `somaxconn` 4096. The matched server listeners reported Send-Q 128 for Fang and 4096 for Gin. This observes the effective queue limit in this run; it does not observe the `listen` syscall argument or queue drain rate. Fang's pinned standard-library source requests backlog 128.

Four synchronized Fang samples had at least one request lasting one second. Their client counts and shared network-namespace counter deltas (`ListenOverflows` / `ListenDrops` / `TCPSynRetrans`) were:

| Condition | Requests ≥1 s | p99 (ms) | Counter deltas |
| --- | ---: | ---: | --- |
| JSON/new-TCP/1024, 4096 requests, traced, repetition 1 | 29 | 86.33 | 30 / 30 / 29 |
| JSON/new-TCP/1024, 4096 requests, client tracing off, repetition 1 | 1 | 86.96 | 2 / 2 / 1 |
| JSON/new-TCP/1024, 4096 requests, queue sampling off, repetition 2 | 15 | 72.31 | 15 / 15 / 15 |
| JSON/new-TCP/1024, 16384 requests, traced, repetition 2 | 167 | 1033.56 | 169 / 169 / 167 |

Per-request timelines are available for the three traced samples, including the sample with queue sampling disabled. Every ≥1 s request in those samples spent at least one second in TCP dial; the maximum dial intervals among those tails were 1055.14, 1011.75, and 1058.41 ms. Their maximum exchange-start-to-first-response-byte intervals were 2.51, 1.71, and 10.23 ms. The untraced sample has no per-request attribution. Both staggered 1024-client Fang samples had zero ≥1 s requests and zero overflow, drop, and SYN-retransmission deltas; the other synchronized Fang samples also had zero ≥1 s requests. These short batches show burst-sensitive connection-establishment tails in some samples, not a sustained capacity limit or proof that a particular listener caused the namespace counter deltas. The sparse queue sampler did not capture the transient event that would connect a tail to a full accept queue.

This historical run did not vary the listener backlog. The pinned `TcpListener::bind` uses a fixed request of 128 and exposes no backlog argument or setter; the separate [Fang backlog comparison](#fang-listen-backlog-comparison) varies Fang's own post-bind configuration. The concurrent accept loop repeatedly calls nonblocking `accept` and admits or closes each result until `WouldBlock`; it does not stop after a fixed batch. A bounded batch is justified only if measurements show that lock reacquisition or handoff limits draining; it must not add an artificial wait to the current hot path.

## Current-poll accept diagnostic

This matrix is no longer available. It instrumented the accepted-socket queue, which [connection slots](../docs/DESIGN.md#bounded-concurrent-server) replace. This section keeps the method and the recorded results. The runs used `0dacc35c5ae66fd00a3d3ad75f315d2e7807d243`, which contains the [harness](https://github.com/hvckfy/Rattle-Fang/blob/0dacc35c5ae66fd00a3d3ad75f315d2e7807d243/benchmarks/run.py) and the recorder patch. Two detached source trees start at the same commit. Only the probe tree receives [the recorder patch](https://github.com/hvckfy/Rattle-Fang/blob/0dacc35c5ae66fd00a3d3ad75f315d2e7807d243/benchmarks/accept-trace.patch), including the buffer-length and clock-ID proof obligations for its clock read. Each builds `//:fang_server` with proofs enabled from its own `benchmarks` workspace, using the same SHA-256-checked third-party compiler prebuilt for the pinned official Rattle source. The artifact includes per-arm build logs, `accept-provenance.log` (revision, workflow identity, patch, workflow, harness, test, documentation, build-file, server-source and proof-file hashes), binary digests, and runner details. Neither arm changes the requested listener backlog or introduces a wait between successful accepts.

Each condition uses two pairs of fresh processes, with opposite stock/probe order. Both arms use the same validated client, warmup, tracing and queue sampling. JSON/new-TCP/1024 uses synchronized 4,096 and 16,384 requests and a 50 ms staggered 4,096-request control. Other synchronized 4,096-request controls use JSON/new-TCP/64, plaintext/new-TCP/256 and JSON/keep-alive/256. `accept-results.json` separates process outcomes, instrumentation elapsed-time deltas, client p99 and one-second tails, and shared network-namespace counter deltas. A failed or incomplete workload pair has no overhead estimate.

Each probe process writes bounded lanes to its own `server.stdout.log` after worker join. Lane 0 is the acceptor; lanes 1–64 are workers. `FANG_EVENT 2 lane monotonic_ns kind fd depth accept_id errno` records an observation; `-1` means unavailable for timestamps, descriptors and raw errno. Depth is meaningful only at queue observations. `FANG_END 1 lane cap retained overflow missing_clock` keeps its seven-field format and accounts for the whole process, including warmup; overflow drops later events. A missing or malformed footer invalidates the parsed trace, not the raw client result. The report retains host-monotonic client subprocess windows for readiness, warmup and measurement. Interval summaries require both endpoints in the measurement window, not simply the same PID. A structurally valid trace with no timestamped events in the measurement window retains its lane counts and recorder-loss totals, but marks `measurement_coverage` unavailable; a probe sample without measured coverage fails the accept matrix. A missing interval is not a zero-duration interval.

The acceptor assigns a process-local `u64` sequence beginning at 1 on successful accept. The private queue carries that ID through dequeue and exchange. Zero means no usable ID, including all accepts after sequence exhaustion; it never joins records. The enqueue-to-dequeue interval starts immediately after insertion and ends immediately after removal, while each side owns the queue guard. It is not mutex wait alone. File descriptors are observations, not join keys. Process-wide admission outcomes distinguish an ordinary observed stop, an accepted socket discarded on stop, a fatal accept or idle wait, and failure of the serving clock used for an accepted socket. A failed *telemetry* clock read instead preserves the event with timestamp `-1`. Missing terminal records do not imply graceful stop.

Probe events and Python subprocess windows both read absolute Linux `CLOCK_MONOTONIC` nanoseconds on the same runner. The probe calls the pinned [`linux::clock_gettime`](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/os/linux.rt#L2621) with clock ID 1 and a 16-byte buffer. It follows the [standard library's timespec decode](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/time/clock.rt#L109-L115): signed little-endian seconds and the low 32 bits of the nanosecond fraction. Python selects the same clock explicitly with `time.clock_gettime_ns(time.CLOCK_MONOTONIC)`. No process-start offset is added or subtracted. The pinned guide treats foreign-function behavior as an axiom: proof-enabled builds check the wrapper's stated obligations, not that the OS returns clock values with the expected epoch or monotonic behavior. That clock-domain relation is an explicit platform assumption and is checked observationally by requiring timestamped accept events inside each measurement window. A structurally valid trace with no in-window events is retained with `measurement_coverage.status: unavailable`; no timestamped `accepted` event also makes coverage unavailable. Either case fails the accept matrix even if the client workload passed.

[Run 50690696256](https://github.com/hvckfy/Rattle-Fang/actions/runs/50690696256) at `3283c41` compares elapsed probe times from a private server origin with absolute host times. Do not use it for accept timing. Run [50685356649](https://github.com/hvckfy/Rattle-Fang/actions/runs/50685356649) also has invalid timing attribution: all 12 probe records have empty `server_trace.value.measurement_events`, although recorder events were retained and all report zero overflow. One `normal_stop` timestamp is `2225838825`, while its host-monotonic measurement window is `[1360842936239, 1361872661731]`. Empty coverage is not evidence that no accepts occurred; this run cannot support accept-time conclusions.

The same run reports 498 requests lasting at least one second, 498 `TCPSynRetrans`, and 504 `ListenDrops`; every slow request is in the synchronized JSON/new-TCP/1024 condition. These are batch observations and shared namespace counters, not a causal backlog finding. Do not attribute them to the listener backlog without a controlled backlog A/B.

The corrected `accept` matrix passed twice on Fang commit `0dacc35c5ae66fd00a3d3ad75f315d2e7807d243`, using the pinned Rattle revision and proof-enabled builds: [run 50719697157](https://github.com/hvckfy/Rattle-Fang/actions/runs/50719697157) and [replication run 50727732181](https://github.com/hvckfy/Rattle-Fang/actions/runs/50727732181), both with artifact `fang-accept-observations-1`. Each run covered 24 fresh processes and 147,456 measured requests with zero errors. All 12 probe samples in each run had measured-window trace coverage, including 66,048 accepted events; recorder overflow and missing-clock counts were zero. Retained trace events were 1,275,061 in the first run and 1,265,879 in the replication. The `accept-results.json` SHA-256 values are `0f129a3cee2b827caf3e919434e2446279fe8588273fa779ad315d3a9402db61` and `3446978493c6c4c8140dffe81bd90539a9b13f9e62cc70e392d2f5be6a320f11`, respectively. Paired stock/probe elapsed deltas ranged from -97.7% to +943.8% in the first run and -83.0% to +4,128.6% in the replication. This repeat confirms usable trace coverage, but the wide and inconsistent paired deltas show substantial instrumentation/workload sensitivity. Neither run tests a runtime optimization or establishes the cause of the synchronized dial tails.

Consecutive accept gaps use observations after the serving clock succeeds; `accepted_time_failure` is not an interval endpoint and breaks the sequence. A separate subset requires a positive identified Recv-Q observation whose entire `ss` command window fits inside the gap; this is evidence of pending accepts **at an observation**, not throughout the gap. Poll/backoff start and return bracket the existing idle-wait helper after guard release, not kernel readiness. A poll hint includes interruption. Guard-release and condition-variable timestamps include scheduling and instrumentation; a worker's exchange interval spans the whole exchange, not just application dispatch. Check raw lanes and trace loss before interpreting percentiles. Only consider a lock-amortization experiment if repeated successful pairs show a material lock/handoff cost specifically in slow bursts relative to matched controls and recorder overhead. Full listener draining already occurs.

## Fang listen backlog comparison

Select `matrix=backlog` in the hosted benchmark workflow. The comparison uses one proof-enabled Fang executable on one runner, with 64 workers, a `queue_capacity` of 1,024, JSON over new loopback TCP connections, and 1,024 clients. Each pair starts fresh servers with `--backlog=128` and the default backlog (4,096); the second repetition reverses their order. Both arms run synchronized and 50 ms staggered starts at 4,096 and 16,384 requests. Neither arm changes any sysctl.

`backlog-results.json` records per-process `diagnostic.requested_backlog`, inode-matched `listener.identity.value.send_q`, kernel settings, traced latency tails, namespace-wide TCP counters before/after the client, response counts/errors, RSS, shutdown time and exit status. Each backlog process also records `shutdown` as `clean`, `harness-timeout/forced-kill`, `server-exited-nonzero`, `not-started`, or `started/unknown` when the server starts but the shutdown result cannot be observed. `shutdown_ms` retains the established duration field for all matrices, and for a forced kill includes the harness timeout rather than only server shutdown time. A backlog process that never starts has `shutdown_ms: null`. The backlog matrix continues after a failed process, so `backlog-results.json` retains both settings and all repetitions. The diagnostic and listener matrices stop on the first failure. The comparison fails if calibration or identity is missing, Send-Q differs from `min(requested, somaxconn)`, or the host cap makes the two limits indistinguishable. Inspect raw dial timelines and missing counter reasons; shared-runner variability, finite batches and shared counters preclude a stable capacity or causal claim.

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

## JSON connection phases

The [connection phase diagnostic](../.github/workflows/json-open-phase.yml)
checks whether changing **when sockets open** changes the JSON keep-alive
latency comparison in [#462](https://github.com/hvckfy/Rattle-Fang/pull/462).
It builds the original proof-enabled servers and Go client, checks all three
[executable digests](open_phase/compare.py) and records the digest and build
information of the separate [diagnostic client](open_phase/main.go).
The listener, response checks, 64 server workers and effective backlog check
are the same in every cell. The original client runs readiness and warm-up
in every process and has its own measurement cells. No switch on the default
client or change to the ordinary matrix is required.

### Schedule

Each measured process has 1,024 sequential workers, 64 HTTP requests per
worker, four successful TCP opens per worker on a complete run and one
outstanding exchange per worker. This closed loop has no target rate, pacing,
retry or deliberate delay. The new client varies two factors independently.

| Factor | Control | Variant |
| --- | --- | --- |
| First connection | Dial inside the first timed request after common release | Release the dials first. Wait for all to return, including errors, then release HTTP work together. |
| Reconnects | Four batches of 16 | Send 16 + d, 16, 16 and 16 − d requests on the four sockets. |

The shifted schedule applies the same offset to a worker’s three reconnect
boundaries. For 64 of the 1,024 workers, the offset is zero.
For worker index `w` starting at zero, `d = (w % 16) - 8`, except when
`w % 32 == 16`, which gives +8. Each residue modulo 16 has 64 workers.
Each extreme shift has 32 workers and the mean shift is zero. The first
and last socket serve 8–24 requests. The aligned control retains the cap
of 16. Changing a boundary while keeping 64 requests and four sockets
requires at least one longer batch. The ordinal shifts do not guarantee
a particular wall-clock spacing.

The [harness](open_phase/compare.py) uses shared four-vCPU placement and
a split of 2+2 logical vCPUs. The metadata records affinity and guest-visible
sibling sets. Neither placement establishes physical host isolation.
For each placement the original client and four new settings each run
six A/B pairs and six A/A pairs on the base image. The four new settings
also run six traced A/B pairs each. Each pair uses adjacent fresh processes.
The first arm alternates. Each of three rotations of the settings also
runs in reverse. Any two settings appear in each relative order on three
passes, including at least one pass with each arm first. This balances
position within a pass. A host can still change speed during a run.
Together the 28 cells comprise 168 pairs and 336 processes. Compare the
new inline, aligned control with the original before interpreting either
factor. A/A variation and the effect of tracing remain visible separately.

### Reading the results

`pairs.json` records every sample and paired percentage change. Each
process retains its raw latencies in worker order, error log, server
observations and shutdown result. Elapsed time starts at HTTP release.
An inline request includes a new dial when needed and ends after response
validation, before explicit client close. Preopening moves 1,024 dials
outside that window. Report setup time and throughput including setup
beside release-to-completion throughput. A successful TCP dial does not
establish application admission. Server timeouts can run during setup.
Server CPU covers the full client subprocess including setup and output.
TCP counters cover the network namespace. Scheduling gaps include client
work and descheduling. Traces use a common monotonic origin at HTTP
release, with negative offsets for preopened sockets. For a complete
ordinary sample, the counts on each side of release follow from the
schedule and total connection count. The new client also counts dial
attempts. Check the separate traces for actual dial times before drawing
conclusions about reconnect spacing.

The [phase analysis](open_phase/observations.py) keeps all 65,536 requests
in the overall nearest-rank P99. Each complete sample has 1,024 first
exchanges, 3,072 reconnects, 57,344 interior reuses and 4,096 last requests
before close. The first exchange remains in the first group after preopening.
Each pair uses the base process’s overall P99 as a common threshold. Counts
strictly above it, ties and phase denominators appear for both arms.
Separately, the 656 slowest observations per process include its own P99.
Ties there use the lower flat index first. An error, omission, wrong socket
schedule or invalid trace fails that sample and the run. The harness keeps
the failure and omits that pair’s comparison. A partial cell gets no
six-pair summary.

### Historical controls

The [full AMD comparison](https://github.com/hvckfy/Rattle-Fang/actions/runs/51482148132/artifacts/17727765088)
and [Intel repeat](https://github.com/hvckfy/Rattle-Fang/actions/runs/51491939632/artifacts/17731026033)
reported +17.72% and +22.94% paired median P99 on the
shared JSON keep-alive workload at 1,024 clients. Separate startup runs
on [EPYC 7763](https://github.com/hvckfy/Rattle-Fang/actions/runs/51500675559/artifacts/17733517944)
and [Xeon 6975P-C](https://github.com/hvckfy/Rattle-Fang/actions/runs/51504891405/artifacts/17736340710)
reported −8.10% and −18.30% shared, and +9.78% and +10.00% split.
The [common-threshold recount](https://github.com/hvckfy/Rattle-Fang/issues/478#issuecomment-8023005568)
found the extra split exceedances concentrated in reconnects on AMD
and first opens on Intel. Each side of the split used two sibling
threads of one guest-visible core. These comparisons leave the mechanism
open. Verification of the new schedule requires a separate hosted run.
