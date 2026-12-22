# Fang

[Documentation website](https://hvckfy.github.io/Rattle-Fang/)

Fang is an experimental HTTP framework for [Rattle](https://github.com/anthropics/rattle). Its verified implementation provides a bounded one-request HTTP/1 exchange, a configurable serial server, exact and compiled method/path routing, ordered pre-handler middleware, request/response metadata, bounded JSON text/string helpers, and fixed error responses. Fang is not production-ready, and its API is not stable. Rattle itself is a research preview and warns against production use.

[Fang, Gin and Axum benchmarks](docs/benchmarks.md) — methodology, verified routine and extended hosted results, artifacts, and limitations.

## Current capabilities

- Register handlers on an owned `App` and start the compiled router on loopback.
- Parse a bounded HTTP/1.0 or HTTP/1.1 request head and reject ambiguous framing.
- Route one request to an exact or compiled method-and-path handler.
- Compose synchronous middleware that continues, returns a response, or fails.
- Return bounded response bodies and fixed, redacted protocol/application errors.
- Expose bounded request bodies, request metadata, response metadata, and JSON text/string helpers.
- Choose fixed or [adaptive bounded workers](docs/DESIGN.md#adaptive-worker-pool); adaptive mode can reduce idle memory at the cost of ramp-up latency after retirement.
- Opt into bounded concurrent [WebSocket sessions](docs/DESIGN.md#websocket-upgrades), which park while idle and do not occupy a worker.
- Verify downstream routing, nested-group, and health examples on hosted Linux CI.

Routed exchanges accept fixed-length bodies and bounded [HTTP/1.1 chunked bodies](docs/DESIGN.md#chunked-request-bodies), with a default decoded limit of 65,536 bytes. `serve_one_with_routes` and `Server::bind` still close after one request per connection. The opt-in [persistent connection policy](docs/DESIGN.md#persistent-connections) supports in-order pipelining up to a request cap. The chunked decoder passed the hosted root, consumer, and extracted-archive checks in [PR #29](https://github.com/hvckfy/Rattle-Fang/pull/29/checks).

FANG-014 adds an opt-in [compiled router](docs/DESIGN.md#compiled-pattern-routing-implemented-hosted-verification-passed) with raw path captures, nested group middleware and method-specific dispatch. The [group example](tests/consumer/group_example.rt) verifies these behaviors; existing exact-route callers do not need to migrate.

FANG-016 adds a configurable serial [standalone server](docs/DESIGN.md#serial-standalone-server-implemented-hosted-verification-passed) with cooperative stop, per-server body limits, and idle/read/write timeouts. Hosted lifecycle checks verify multiple connections, timeout behavior, limits, and stop semantics. Stop does not interrupt an active synchronous handler or promise a hard deadline.

An independent optional [Protocol Buffers codec](packages/fang-protobuf/README.md) provides bounded native scalar, nested and repeated wire encoding/decoding, verified against an official implementation. It adds no dependency to ordinary Fang and does not implement HTTP/2 or gRPC serving.

## Quick start

A separate Rattle project can use a Fang checkout through Bazel's `local_path_override`; the tested arrangement is in [`tests/consumer/MODULE.bazel`](tests/consumer/MODULE.bazel). It requires the pinned Rattle toolchain and Bazel version documented in [status](docs/STATUS.md#rattle-baseline). There is no registry package.

The [App example](tests/consumer/app_example.rt) registers `GET /healthz` and serves it on `127.0.0.1:8080`:

```rattle
#![dialect(Rust)]

use fang::{App, Response};
use std::io;

fn main() -> io::Result<()> {
    let mut app = App::new();
    app.get(b"/healthz", |_, _| Response::text("ready\n"))?;
    app.run()
}
```

`run()` blocks and serves connections serially. `run_on(address)` selects a different address; `into_router()` compiles without opening a socket. The [getting-started guide](docs/GETTING_STARTED.md) covers the hosted App smoke test and the lower-level one-shot health example. See [status](docs/STATUS.md) for verification scope.

## Development and license

Want to contribute? [Check open issues](https://github.com/hvckfy/Rattle-Fang/issues) and [claim a task](CONTRIBUTING.md#claim-a-task) before starting. If your change has no issue yet, open one first.

See the [project plan](PLAN.md) for the Gin-referenced feature matrix and sequenced roadmap, the [documentation index](docs/README.md) for current guides, and [CONTRIBUTING](CONTRIBUTING.md) for the hosted verification workflow.

Fang is licensed under [Apache License 2.0](LICENSE). The planned `v0.1.0` source release is not published; its hosted reproduction checks and required tag-protection prerequisite are tracked under FANG-010.
