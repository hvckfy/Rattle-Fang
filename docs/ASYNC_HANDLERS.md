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
profiler's existing `handler` elapsed span covers the initial application call,
not the later continuation; process totals still include both. Errors during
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
waits expire at their supplied deadline. Stop, timeout and kernel HUP/error
cancel pending continuations by dropping their owned state. An orderly peer
half-close is not treated as cancellation; a peer FIN alone can be ambiguous,
so a disconnected peer may retain a slot until readiness or deadline.
A continuation already running is not preempted. Generation-tagged one-shot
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
