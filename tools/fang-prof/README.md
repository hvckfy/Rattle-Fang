# Optional Fang profiler

This directory contains a standalone Linux process observer and a separate Rattle application-stage library. Neither is required by Fang or linked into ordinary Fang builds. The toolkit does not change listener, worker, parser or allocator behavior.

## Observe an existing process

Run on Linux as a user allowed to read the target's procfs records. The command does not start, signal, stop or modify the target. The output directory must not exist.

```sh
python3 tools/fang-prof/fang_prof.py --pid 1234 --seconds 3 --interval 0.25 --output profile
```

- `profile.json`: versioned data, timed snapshots, process identity, CPU ticks converted to seconds and percent of one logical CPU, thread counts, context switches, RSS and peak RSS, anonymous/file/shared RSS and proportional memory (PSS), when available.
- `summary.md`: readable summary of the final memory snapshot, CPU and thread context-switch deltas, and optional perf support.

CPU is accounted for the process only, not descendants, kernel socket memory, or the load generator. A zero tick delta is limited by the clock tick resolution. Each snapshot is a short sequence of reads, not an atomic kernel snapshot. Threads that start or retire between observations can make context-switch deltas incomplete; this is reported explicitly when observed. Unavailable fields have a null value and a reason. PID reuse is checked using process start ticks; this observer cannot guarantee liveness outside a read.

Mapping summaries contain only counts and virtual byte totals by anonymous, special, shared-memory or file/device category. They omit raw mapping addresses and paths; they are not per-mapping RSS, PSS or allocator accounting. `smaps_rollup` and Linux status values give process-wide resident information, and may be denied or absent. No request path, query, header, cookie, credential, body, command line or environment is collected.

Duration is limited to 30 seconds; intervals must be at least 0.1 seconds. Process-file reads, thread enumeration, sample count and optional perf collection are bounded. Short-lived processes can end before the final sample; the report then records a partial measurement. Observation consumes CPU and may alter the workload.

## Optional perf and compiler fidelity

Add `--perf stat` to try task-clock, context switches, cycles and instructions, or `--perf flat` to try 49 Hz flat CPU-clock symbols. These modes are independent. If the installed perf, kernel or permissions prevent collection, the procfs observer still runs and perf is reported as unavailable. No privilege elevation, kernel setting changes or proof changes are made. Raw perf data and logs are temporary; only bounded numeric counters or flat sanitized symbols are exported. The reported share is sampled CPU time, not an end-to-end stage duration.

The [hosted fixture workflow](../../.github/workflows/profiler.yml) inspects ELF function symbols and the presence of debug and unwind sections on the exact proof-enabled O3 binary, records actual perf permission outcomes, and retains the results. Section presence does not establish correct source lines, inline frames or usable call stacks. Call stacks are deliberately not collected; source-level/inlining fidelity remains unverified. A missing or unresolved symbol is not evidence that a function used no CPU.

## Explicit application-stage timing

The separate Bazel module `fang_prof` exposes a `Meter` for one fixed application-defined stage. Allocate a fixed number of meters at setup, not one per request, URL, label or client. Begin and finish a span explicitly around the operation; finish also accepts a caller-supplied logical buffer byte count. Clock reads occur for every sixteenth call; counts and durations are aggregated under a lock with saturating integer counters. There is no sample log, per-request allocation, background thread or automatic global registration. Logical bytes count sampled successful spans, not heap usage.

Use [fixture.rt](fixture.rt) as the exact consumer example. The fixture selects distinct baseline and instrumented callbacks during route registration, so the baseline takes no meter, sampling branch, lock or timing call on its request path. It times a fixed waiting handler, a CPU-intensive handler and a handler that constructs a bounded response buffer. Export aggregate totals after the server ends. Do not send raw user data or dynamically generated labels to a profile collector.

Only explicit application operations are timed. Handler duration includes any synchronous waiting in that operation, and buffer size is supplied by the code. Total process CPU and elapsed handler time are distinct quantities. This initial toolkit does not time the internal HTTP parser, router dispatch, serializer, socket I/O, readiness, admission or worker wait separately. It does not instrument the allocator, attribute per-thread stack RSS or distinguish inlined compiler frames. Those require verified internal instrumentation or toolchain support; the standalone observer does not infer them from aggregate counters.

## Hosted verification

The [profiler workflow](../../.github/workflows/profiler.yml) installs the pinned compiler on GitHub-hosted Ubuntu Linux. It tests parser bounds, uses the independent Bazel module to build the fixture with proofs enabled and O3, and executes the same validated request sequence for both baseline and instrumented callback arms, in alternating order. Three repetitions for each workload report median throughput and P99 with no performance pass/fail threshold. Separate external-observation arms capture procfs and optional perf. The fixed observation interval can contain idle time, so external profiles are not normalized per request or treated as pure handler timings.

Inspect the `fang-prof-<attempt>` artifact for `comparison.json` and the individual external `profile.json` and `summary.md` files. CPU, wait and buffer work are deliberately different workloads. Do not generalize a shared-runner comparison to production or claim that all internal stages have been attributed. The initial workflow must pass before these examples are described as hosted-verified.
