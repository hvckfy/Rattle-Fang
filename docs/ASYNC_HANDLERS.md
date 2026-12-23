# Owned HTTP continuations (experimental)

The fixed concurrent server can park an opt-in HTTP response while an owned
one-shot Linux timer or TCP readiness source waits. The worker is released;
the connection stays in the server's bounded slot pool. On readiness, a worker
executes the continuation at most once and writes its bounded response. The
ordinary synchronous handler interface stays unchanged.

```rust
app.get(b"/delay", |_, _| {
    Response::defer_after(Duration::from_millis(20), || Ok(b"done".to_vec()))
})?;
```

The continuation owns everything it needs and returns only a body; set headers
on the response draft in the initial handler. The middleware and response
policies run before suspension, not again when the body arrives. The optional
[isolated profiler](../tools/fang-prof/README.md#deferred-lifecycle-and-logical-suffix-sizes) separates the initial `handler`, userspace parked wait, actual `deferred_callback`, and wider `resume` elapsed scopes. A wait ending at resume entry does not guarantee callback execution; a terminal wait ends at disposal. Logical buffered suffix copy/restore sizes are not allocator accounting; process totals include all these phases. Errors during
continuation execution use the fixed application-error response. The deferred
body is subject to the configured response-body limit.

`Response::defer_readable` takes ownership of an already-open TCP stream;
the continuation receives it in nonblocking mode and must handle readiness,
EOF, WouldBlock and errors without blocking. This is not an asynchronous
connect, write, general Future executor or database driver. Captured state
is owned by the closure; applications remain responsible for bounding it.
Nonblocking mode affects other handles to the same socket description; a caller
should not use those handles concurrently. Socket wait registrations are explicitly
removed before ownership leaves the pool, including cancellation.
The server retains only the bounded unread receive-buffer suffix, response
metadata, one wait descriptor and the continuation. A pending wait shares the
queue-sized parking allowance with WebSocket upgrades; excess admission returns
503. The serial and adaptive servers do not support this experimental API.

Waits must be nonzero and at most 60 seconds. A timer has additional bounded
scheduling grace of at most the configured read timeout and 60 seconds. Socket
waits expire at their supplied deadline. Stop, timeout and HUP/error on the client connection cancel pending continuations by dropping their owned state. HUP/error on the owned readable TCP source resumes its continuation; the callback handles EOF or error without blocking. An orderly peer
half-close is not treated as cancellation; a peer FIN alone can be ambiguous,
so a disconnected peer may retain a slot until readiness or deadline.
A continuation already running is not preempted. `ServerConfig::handler_timeout` and
`Request::interruption()` apply to the initial synchronous dispatch only; the
resumed continuation does not receive the request, so it gets no deadline or
interruption report and must bound its own work. Generation-tagged one-shot
reports prevent stale wakeups from claiming a later parked connection.

## Pinned toolchain inventory

Rattle revision [3237c1496bb7566637d2bacf51c67d8c984d4e56](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56)
defines [Future::poll](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/core/src/future.rt),
[Context and Waker](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/core/src/task.rt),
and [Arc Wake](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/task.rt).
The finish contract on a poll is not a guarantee of eventual readiness.
The pinned [Linux wrappers](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/os/linux.rt)
expose epoll and timerfd operations. This prototype uses those owned
descriptors and the existing shared readiness set, not a no-op waker polling
loop, sleeping handler or unbounded additional worker pool. No ready-made
general reactor/executor was established by this inventory.

## Hosted comparison

The waiting-async matrix includes the existing blocking Fang worker counts,
Gin and Axum, and one 64-worker Fang deferred arm. All arms use the same
request counts at delays of 1, 20 and 100 ms and 64, 256 and 1024 clients.
At 20 ms and 1024 clients, a separate mixed cell alternates immediate plaintext
and delayed JSON on every connection, starting in opposite phases on alternate
clients. The retained per-class P99 separates ordinary traffic from deliberate
waits. These are closed-loop loopback workloads; reported elapsed delay and
latency include scheduler, client, and response-processing costs. The actual
hosted artifact, rather than the specified delay, determines the results.

## Hosted evaluation results

[Run 51148501469](https://github.com/hvckfy/Rattle-Fang/actions/runs/51148501469),
[raw artifact 17588541494](https://github.com/hvckfy/Rattle-Fang/actions/runs/51148501469/artifacts/17588541494),
head `e2f57015669a43b3e16614254d83cc7bce64b974`, pinned compiler, proof-enabled O3.
Runner Ubuntu 24.04, AMD EPYC 7763, four shared CPUs (server and driver compete
for CPU), Go 1.26.12/Gin 1.12.0, Axum 0.8.9/Tokio 1.54.2. All 300 samples
passed; 4,915,200 validated measurement requests, zero errors and unattempted
requests. Cells below show medians from five repetitions. Each tuple is
**req/s / P99 ms / P99.9 ms / server CPU µs per request / peak process RSS MiB**.
The artifact includes all blocking-worker arms (64, 256, 1024), client CPU,
context switches, wall time and raw requests.

| Delay ms | Clients | Payload | Fang deferred (64) | Gin | Axum |
| ---: | ---: | --- | --- | --- | --- |
| 1 | 64 | json | 45,011 / 2.76 / 5.11 / 39.1 / 5.1 | 30,926 / 3.79 / 4.80 / 42.7 / 16.6 | 22,954 / 4.00 / 6.69 / 25.6 / 5.6 |
| 1 | 256 | json | 56,803 / 11.97 / 17.62 / 36.6 / 5.3 | 55,132 / 12.33 / 16.31 / 37.8 / 24.2 | 60,102 / 10.34 / 18.67 / 22.0 / 10.4 |
| 1 | 1024 | json | 54,437 / 58.41 / 86.67 / 37.2 / 5.3 | 54,188 / 72.01 / 93.83 / 39.7 / 51.2 | 71,287 / 52.73 / 64.43 / 22.0 / 25.0 |
| 20 | 64 | json | 3,176 / 20.57 / 21.61 / 54.3 / 4.8 | 3,063 / 22.27 / 23.35 / 56.8 / 16.8 | 2,987 / 22.59 / 23.67 / 39.1 / 5.3 |
| 20 | 256 | json | 12,394 / 26.34 / 32.86 / 48.2 / 5.2 | 12,004 / 25.88 / 34.99 / 48.2 / 24.8 | 11,563 / 25.31 / 33.03 / 28.1 / 9.5 |
| 20 | 1024 | json | 40,500 / 51.56 / 63.48 / 38.5 / 6.5 | 35,606 / 58.46 / 70.11 / 44.6 / 58.7 | 37,672 / 60.44 / 71.74 / 24.4 / 24.3 |
| 100 | 64 | json | 638 / 101.68 / 102.98 / 57.4 / 5.0 | 634 / 102.48 / 103.66 / 61.0 / 16.8 | 631 / 102.63 / 103.72 / 45.8 / 5.4 |
| 100 | 256 | json | 2,545 / 103.50 / 110.44 / 50.0 / 5.3 | 2,525 / 104.58 / 110.71 / 53.7 / 25.3 | 2,509 / 105.42 / 112.73 / 32.3 / 9.4 |
| 100 | 1024 | json | 9,761 / 135.23 / 143.01 / 45.2 / 6.4 | 9,657 / 139.92 / 156.31 / 48.2 / 56.8 | 9,665 / 135.58 / 144.79 / 26.9 / 25.0 |
| 20 | 1024 | mixed | 56,467 / 50.88 / 62.60 / 27.5 / 5.9 | 46,651 / 62.49 / 80.47 / 40.3 / 56.7 | 58,415 / 57.96 / 67.85 / 22.0 / 23.2 |

At 1024 clients with 20 ms wait, blocking Fang (1024 workers) used 49.1 MiB,
38,641 req/s, P99 55.28 ms and 40.3 µs CPU/req; deferred Fang used 6.5 MiB,
40,500 req/s, P99 51.56 ms and 38.5 µs CPU/req. Fang deferred reduced process
RSS by about 87% versus blocking Fang and 73% versus Axum, while improving
throughput and P99 over both in this cell. At 100 ms/1024, throughput and tail
were close with Axum, but Fang still used about 74% less process RSS.
At 1 ms/1024, deferred Fang lost throughput and tails to Axum and to the
best blocking Fang arm; Axum used less server CPU per request in every
measured cell. A timerfd per request is not free, and RSS does not count
kernel descriptor or socket storage. Client and server CPU are shared;
closed-loop results should not be read as isolated server capacity.

In the 20 ms/1024 mixed cell, fast plaintext P99 was 39.59 ms for deferred
Fang, 46.15 for Gin and 46.86 for Axum. Delayed JSON P99 was 55.84, 66.93
and 64.31 ms respectively. This is an opt-in resource/latency trade-off, not
a universal speed or CPU win. The comparison measures this exact revision,
not subsequent source revisions or arbitrary database/future workloads.

## Final ordinary HTTP regression

The final synchronized merged implementation `61ab3eefdb29440b0cf43b5f8881880663234225` is compared with base `1e34c56cc68cf96c482f8d3a55b8c2d5c244d103` in [run 51157463293](https://github.com/hvckfy/Rattle-Fang/actions/runs/51157463293), with [raw artifact](https://github.com/hvckfy/Rattle-Fang/actions/runs/51157463293/artifacts/17591435705). All 384 matched samples and 25,165,824 measured requests passed with zero errors or unattempted requests. Geometric means of the 16 paired cell medians changed throughput −0.322%, P99 +0.339%, CPU/request +0.233% and RSS +0.837% (approximately 32 KiB). Cell medians varied. This matched runner did not establish a material ordinary default-path slowdown. The earlier 300-sample waiting/mixed result remains scoped to its exact recorded revision, not this later regression run. The ordinary synchronous API and defaults are unchanged.
