# Stream a prepared child into a response

`fang_process_stream` 0.1.0 is an experimental checkout-only adapter for Fang 0.2.0. It targets x86-64 Linux with glibc 2.34 or later, Bazel 9.3.1 and Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`. The library uses the [pinned optional rattle_process 0.2.0 checkout](../../README.md#optional-external-process-library-checkout) and its existing foreign calls. Fang's default build has no process dependency. The HTTPS dependency belongs to the test executable.

## Construct a response

In a consuming Bazel root, declare `fang_process_stream`, `fang`, `rattle_process` and `rattle` and map the first three to this package, the Fang checkout and its initialized process submodule. Use the same Rattle pin and foreign-image toolchain as [MODULE.bazel](MODULE.bazel). Add `@fang_process_stream//:fang_process_stream` to the consuming rule and account for `rattle_process::ffi::*` at the final executable boundary.

This handler starts a fixed executable without a shell. Its only output is the six bytes `report`. The [loopback consumer](tests/fixture.rt) also serves a real Git archive.

```rattle
#![dialect(Rust)]

use fang::{App, ApplicationError, Request, RequestValues};
use fang_process_stream::ProcessStream;
use rattle_process::{Command, Group, Stdio};
use std::time::{Duration, Instant};

fn main() -> std::io::Result<()> {
    let mut app = App::new();
    app.get(b"/export", |req: &Request, _: &mut RequestValues| {
        if req.interruption().is_some() { return Err(ApplicationError::ServiceUnavailable); }
        let end = Instant::try_now().map_err(|_| ApplicationError::Internal)?
            .checked_add(Duration::from_secs(3)).ok_or(ApplicationError::Internal)?;
        let child = Command::new(b"/usr/bin/printf").arg(b"%s").arg(b"report")
            .stdin(Stdio::Null).stdout(Stdio::Pipe).stderr(Stdio::Null)
            .group(Group::NewGroup).spawn().map_err(|_| ApplicationError::ServiceUnavailable)?;
        let mut response = ProcessStream::new(child, (), end, 4096)
            .and_then(|stream| stream.response(Vec::new(), Some(6)))
            .map_err(|_| ApplicationError::Internal)?;
        response.content_type(b"application/octet-stream").map_err(|_| ApplicationError::Internal)?;
        Ok(response)
    })?;
    app.run()
}
```

## Ownership and limits

The adapter needs Fang's one-shot synchronous `FnOnce` producer. The
response owns the child and any retained prefix until the worker calls
the producer or discards the draft. The producer moves the job directly
into the write loop without locking. The permit only needs `Send`.
Rattle's [TakeOnce](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/core/src/sync/take_once.rt)
keeps it private inside a shareable draft until the child owner drops.
No call takes the permit out during cleanup.

- Authorize, choose the executable, working directory, arguments, environment and media type, and acquire admission before spawning. Pass an owned `Send + 'static` permit with a destructor. The example uses `()` on a serial server. Bound total simultaneous children separately from the byte limit.
- `new` consumes the permit and unreaped child even on rejection. It takes the only stdout reader and closes any remaining stdin writer. Supply a prepared input file, closed input or null stdin. Use null or separately managed stderr. An attached stderr pipe is rejected to avoid deadlock. Any detached descriptors, readers and their limits stay with the caller.
- Use a new process group for commands with helpers. Discarding an unconsumed draft, replacing its body, HEAD, failed headers, cancellation or failed streaming drops the owner. For an unreaped child it requests SIGKILL on the child's own group, falls back to the child, closes the read end and waits before dropping the permit. A completed wait caches status. Cleanup is synchronous and best effort on OS errors. The caller must retain permission to signal the child, avoid competing reapers and exclude detached or daemonizing descendants. There is no cleanup guarantee after process abort.
- `read(req, buffer)` checks request interruption during optional protocol parsing. Use a nonempty buffer. Each short read returns immediately. The cumulative preflight cap is 65,536 bytes. Return over-read body bytes via `response(initial, expected)`. Consumed protocol headers are outside the body budget. Preflight errors invalidate the draft.
- Body limits count bytes across initial data and stdout. The optional exact length must fit the maximum. Zero permits only an empty body. The initial vector's capacity and the read buffer are each bounded by 65,536 bytes. Set `with_chunk_bytes(1..=65536)` to fit Fang's per-write `response_body_limit` when smaller. Each write finishes before the next read. Pipe, socket, TLS, child and caller allocations are separate.
- The absolute monotonic deadline covers preflight, production and waiting for exit. `with_cancellation(Arc<AtomicBool>)` accepts a one-way caller signal. Idle waits sample it and Fang's writer budget at most every 100 ms, subject to scheduling and system calls. A blocked write uses Fang's separate total `write_timeout` and can outlast the child deadline. Set both budgets. During production Fang detects a lost peer on writes. A silent child can therefore occupy a worker until cancellation or timeout. This is the synchronous path. [Non-blocking streams](https://github.com/hvckfy/Rattle-Fang/issues/690) remain separate.

## Failure on the wire

The caller can still choose an HTTP error before returning the draft. After the HTTP/1.1 200 head, successful completion requires EOF, any declared exact length, a successful child exit and a live writer within the deadlines. A failed transfer ends without the terminal zero chunk. Clients must reject incomplete chunked bodies. HEAD suppresses the producer. Non-HEAD HTTP/1.0 follows Fang's fixed 500 policy. No HTTP/2 streaming is offered.

## Hosted integration and measurement

The [response ownership benchmark](../fang-files/http/bench/README.md)
compares the mutex handoff and direct move with identical synthetic bytes.
It excludes process setup and pipe I/O.

The [paired Linux harness](../fang-git-http/bench/README.md) serves matching
ZIP archives with the pinned RattleForge producer and this package. It runs
both free and paced reads and records each pair with its input digest. Use
the standalone client below for externally provisioned servers or TLS.

Both HTTP and authenticated HTTPS remain unverified. For approved remote Linux runs, the standalone targets are `//:fang_process_stream`, `//:process_stream_test` and `//:process_fixture`. Invoke `python3 tests/integration.py bazel-bin/process_fixture` from this package with Git, Python 3 and the OpenSSL CLI installed. The client exercises short reads gated by a client acknowledgement, empty output, partial failure, excess and missing bytes, silent and post-EOF timeouts, cancellation, stalled and disconnected peers, HEAD and a disposable Git archive. It checks release markers against Linux process state.

For [#731](https://github.com/hvckfy/Rattle-Fang/issues/731), serve identical archive bytes from the [reference producer](https://github.com/hvckfy/RattleForge/blob/4619a1422b8c93291a7da035fead59bb277fcddf/forge_git_http/src/download.rt) and this adapter in isolated local test servers with matching workers and sufficient deadlines. Run `tests/compare.py --before PID URL HEALTH_URL --after PID URL HEALTH_URL` with Python 3. Use `--ca FILE` for a test trust root and `--mib-per-second N` to pace the reader. Compare fresh processes at matched payload sizes, both paced and at a rate above link capacity. The script rejects unmatched payloads and reports throughput, process and waited-child CPU time, server lifetime peak RSS, sampled direct-child RSS and p99 of concurrent small requests. Sampling can miss short-lived children. No benchmark or hosted verification result is claimed.
