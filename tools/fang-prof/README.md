# Optional Fang profiler

This directory contains a standalone Linux process observer and a separate Rattle application-stage library. Neither is required by Fang or linked into ordinary Fang builds. The toolkit does not change listener, worker, parser or allocator behavior.

## Observe an existing process

Run on Linux as a user allowed to read the target's procfs records. The command does not start, signal, stop or modify the target. The output directory must not exist.

```sh
python3 tools/fang-prof/fang_prof.py --pid 1234 --seconds 3 --interval 0.25 --output profile
```

- `profile.json`: versioned data, timed snapshots, process identity, CPU ticks converted to seconds and percent of one logical CPU, thread counts, context switches, RSS and peak RSS, anonymous/file/shared RSS and proportional memory (PSS), when available.
- `summary.md`: readable summary of the final memory snapshot, CPU and thread context-switch deltas, and optional perf support.

CPU is accounted for the process only, not descendants, kernel socket memory, or the load generator. A zero tick delta is limited by the clock tick resolution. Each snapshot is a short sequence of reads, not an atomic kernel snapshot. Threads that start or retire between observations can make context-switch deltas incomplete; this is reported explicitly when observed. Unavailable fields have a null value and a reason. PID reuse is checked using process start ticks before and after each snapshot and immediately before perf attach and after collection. Perf values are discarded if the original identity is lost or unreadable; this observer cannot guarantee liveness outside a read.

Mapping summaries contain only counts and virtual byte totals by anonymous, special, shared-memory or file/device category. They omit raw mapping addresses and paths; they are not per-mapping RSS, PSS or allocator accounting. `smaps_rollup` and Linux status values give process-wide resident information, and may be denied or absent. No request path, query, header, cookie, credential, body, command line or environment is collected.

Duration is limited to 30 seconds; intervals must be at least 0.1 seconds. Process-file reads, thread enumeration, sample count and optional perf collection are bounded. Short-lived processes can end before the final sample; the report then records a partial measurement. Observation consumes CPU and may alter the workload.

## Optional perf and compiler fidelity

Add `--perf stat` to try task-clock, context switches, cycles and instructions, or `--perf flat` to try 49 Hz flat CPU-clock symbols. These modes are independent. If the installed perf, kernel, process identity or permissions prevent collection, the procfs observer still produces available measurements and perf is reported as unavailable. When some but not all requested counters are measured, the perf counter report is partial. No privilege elevation, kernel setting changes or proof changes are made. Raw perf data and logs are temporary; only bounded numeric counters or flat sanitized symbols are exported. The reported share is sampled CPU time, not an end-to-end stage duration.

The [hosted fixture workflow](../../.github/workflows/profiler.yml) inspects ELF function symbols and the presence of debug and unwind sections on the exact proof-enabled O3 binary, records actual perf permission outcomes, and retains the results. Section presence does not establish correct source lines, inline frames or usable call stacks. Call stacks are deliberately not collected; source-level/inlining fidelity remains unverified. A missing or unresolved symbol is not evidence that a function used no CPU.

## Explicit application-stage timing

The separate Bazel module `fang_prof` exposes a `Meter` for one fixed application-defined stage. Allocate a fixed number of meters at setup, not one per request, URL, label or client. Begin and finish a span explicitly around the operation; finish also accepts a caller-supplied logical buffer byte count. Clock reads occur for every sixteenth call; counts and durations are aggregated under a lock with saturating integer counters. There is no sample log, per-request allocation, background thread or automatic global registration. Logical bytes count sampled successful spans, not heap usage.

Use [fixture.rt](fixture.rt) as the exact consumer example. The fixture selects distinct baseline and instrumented callbacks during route registration, so the baseline takes no meter, sampling branch, lock or timing call on its request path. It times a fixed waiting handler, a CPU-intensive handler and a handler that constructs a bounded response buffer. Export aggregate totals after the server ends. Do not send raw user data or dynamically generated labels to a profile collector.

Handler duration includes synchronous waiting in that operation, and buffer size is supplied by the code. For [owned HTTP continuations](../../docs/ASYNC_HANDLERS.md), the existing handler span covers the initial application call, not the later resumed callback; process totals still include both. Process CPU and elapsed handler time are distinct quantities. The standalone observer cannot infer internal stages from aggregate process counters.

## Isolated core instrumentation

For investigation of core request stages, [prepare_core.py](prepare_core.py) materializes a fresh copy from the exact Git checkout and injects fixed spans at checked source anchors. The source checkout is not modified and the ordinary Fang target does not contain these calls or counters. The generated copy requests dependency codegen interfaces for static counter initialization (`const_eval = True`) and must build with the same compiler and proofs; a missing or ambiguous anchor fails preparation rather than silently skipping a stage. Hosted CI executes root protocol and loopback tests on this copy before building the instrumented fixture.

The spans measure elapsed duration for every sixteenth call to each fixed operation:

| Stage | Measured scope |
| --- | --- |
| Head buffer | Parsing a buffered head fragment and cursor handling, excluding socket fill. Bytes are offered to the fragment, not necessarily consumed. |
| Body read | Buffered request-body/framing work, including any body socket reads. |
| Route lookup | Finding the best complete method/path match. |
| Dispatch | Compiled routing and response policy, including middleware and handler spans. |
| Pre/post middleware and contextual pre | Entered pre chains, individual posts and contextual pre callbacks. |
| Handler | Application callback, including any synchronous waiting it performs. |
| Serialize | Buffered response serialization; bytes are offered body bytes, not measured allocations. |
| Socket fill/receive/body read/write | Input refill, nonblocking socket receive, direct fixed-body socket read and buffered response write, respectively. Direct-read bytes are offered capacity, not measured received bytes. |
| Readiness and worker wait | Epoll report calls and worker wait/rest logic, not kernel scheduler attribution. |
| Admission and slot claim | Server connection admission and slot lookup, not TCP handshake or listen-queue dwell. |
| Body reservation | Request body-budget reservation calls and offered logical bytes, not allocator accounting. |

These aggregates overlap, use different sampling tickets and include wall-clock waiting. Do not sum them into exclusive CPU time or extrapolate them to a per-request trace. They do not cover every stream/WebSocket operation, kernel waits, exact allocation sites, per-thread stack RSS or inlined compiler frames. The generated instrumentation deliberately shares no production code path when disabled.

## Bounded request-stage timeline

The isolated core fixture also exports a sampled timeline. No timeline source, static storage, request ID, branch or timing call is added to the ordinary Fang build. Choose the cohort rate and maximum retained spans when preparing the separate checkout:

```sh
python3 -I tools/fang-prof/prepare_core.py --source . --destination /tmp/fang-prof-core \
  --sample-rate 16 --trace-capacity 16384
```

Both settings accept integers from 1 through 65,536. The default retains up to 16,384 completed spans per process. The collector preallocates this bounded vector at fixture startup, never extends it beyond the cap, and discards later spans at capacity. A selected worker attempts a single atomic writer gate: it drops a contended span instead of waiting for another trace writer. The legacy aggregate meters still take their existing locks. This is diagnostic instrumentation, not a claim of negligible latency or allocator overhead.

Each recorded span contains only a fixed numeric stage ID, optional opaque correlation identity, start and elapsed nanoseconds, and the same logical offered-byte count as the aggregate meter. No request path, header value, body, network address, thread label or user ID is recorded. The clock is process-local monotonic time relative to trace initialization, not wall-clock time or a cross-machine timestamp.

For concurrent native HTTP/1, the isolated source assigns each admitted connection a non-reused process-local admission generation, independent of the slot's kernel registration turn. The identity combines slot, admission generation and one-based next response ordinal; a cohort is selected deterministically from the whole identity. Thus nested parse, dispatch, handler, serialize and write spans retain the same identity across one synchronous exchange, including pipelined requests. A receive without an eventual request can share the next ordinal with a later attempt. Generation exhaustion disables new identities instead of reusing them. This is an attempted-request correlation, not an external request-ID protocol.

The timeline adds spans for the concurrent accept call, joining/leaving the readiness watch, the exchange loop, parking, releasing, finishing, and initiating or resuming an owned continuation. Accept, readiness, worker wait and slot claim have no request identity before a lease is available; these are sampled independently at the configured interval. They are counts/durations of the observed userspace calls, not exact listen-queue dwell, packet arrival, scheduler off-CPU stacks, or syscall attribution. A receive may contain multiple requests. Deferred initiation/resume have the same admission generation and ordinal, but their suspended interval and resumed callback do not yet have separate duration spans. Resume ends its span before a buffered next request is dispatched. The HTTP exchange ends its span before handing off an upgrade, and the upgrade response and immediate WebSocket activity remain uncorrelated. Park/release/finish invoked by admission or maintenance/expiry can also be uncorrelated. WebSocket, TLS, HTTP/2, RPC, and serial HTTP request-level timelines remain planned. Unsupported paths can still contribute ordinary uncorrelated aggregate spans.

The machine-readable timeline reports retained events, capacity drops, contended drops, missing clocks and explicit counter-overflow/generation-exhaustion flags. A saturated counter invalidates the combined outcome total. Zero retained spans have null percentiles, not a synthetic zero-duration observation. The report computes nearest-rank P50/P95/P99/P99.9, count and total over the retained samples only; partial traces and saturation can bias the distribution. Do not sum nested durations, compare clock offsets across processes, or interpret independently sampled stage percentiles as a request's latency decomposition. Timeline duration includes waiting and preemption. Neither it nor logical offered bytes measures exclusive CPU or allocations.

## Hosted verification

The [profiler workflow](../../.github/workflows/profiler.yml) installs the pinned compiler on GitHub-hosted Ubuntu Linux. It tests parser bounds, uses the independent Bazel module to build the fixture with proofs enabled and O3, and executes the same validated request sequence for both baseline and instrumented callback arms, in rotated order. Three repetitions for each workload rotate baseline, application-meter and isolated-core-meter arms and report median throughput and P99 with no performance pass/fail threshold. CI checks the legacy aggregate sampling ratio, bounded timeline schema and retained handler/exchange timestamp containment, and guards against moving the head-fragment timing inside the byte loop on this fixed short-header fixture. The buffer workload validates a bounded 16 KiB POST body and a 64 KiB response, and all workloads validate the middleware response header. Separate external-observation arms capture procfs and optional perf. The fixed observation interval can contain idle time, so external profiles are not normalized per request or treated as pure handler timings.

Inspect the `fang-prof-<attempt>` artifact for `comparison.json`, the compact human-readable `comparison.md` stage/workload and retained timeline percentile tables, and the individual external `profile.json` and `summary.md` files. CPU, wait and buffer work are deliberately different workloads. Do not generalize a shared-runner comparison to production or claim that all internal stages have been attributed. The [exact hosted run 51134177293](https://github.com/hvckfy/Rattle-Fang/actions/runs/51134177293) at `12631e50fa462851e8316c897cf828e07790e9cc` passed the proof-enabled fixtures, both O3 builds and all matched samples. Its [structured results](https://github.com/hvckfy/Rattle-Fang/actions/runs/51134177293/artifacts/17578304164) from the earlier aggregate-only implementation retain 32 records, 32,768 validated HTTP requests, 18 fixed core stages, 9,051 selected core spans and 576 selected application spans, zero missing clocks. Both optional perf modes were denied by runner policy; procfs CPU, RSS/PSS and context-switch fallback remained available. The ELF had symbols but lacked line and unwind information, so exact source-line, call-chain, allocator and stack attribution are not claimed. The result verifies the scoped toolkit, not general absence of overhead or production performance.
