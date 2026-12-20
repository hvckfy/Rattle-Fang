# Fang

Fang is an experimental HTTP framework for [Rattle](https://github.com/anthropics/rattle). Its verified implementation provides a bounded one-request HTTP/1 exchange, a configurable serial server, exact and compiled method/path routing, ordered pre-handler middleware, request/response metadata, bounded JSON text/string helpers, and fixed error responses. Fang is not production-ready, and its API is not stable. Rattle itself is a research preview and warns against production use.

## Current capabilities

- Parse a bounded HTTP/1.0 or HTTP/1.1 request head and reject ambiguous framing.
- Route one request to an exact or compiled method-and-path handler.
- Compose synchronous middleware that continues, returns a response, or fails.
- Return bounded response bodies and fixed, redacted protocol/application errors.
- Expose bounded request bodies, request metadata, response metadata, and JSON text/string helpers.
- Verify downstream routing, nested-group, and health examples on hosted Linux CI.

The exchange accepts bounded fixed-length request bodies and exposes request headers, query data, validated response metadata, and bounded JSON text/string helpers. A call to `serve_one_with_routes` blocks until a connection arrives and then handles one request. `Server::bind` also closes after one request per connection. FANG-020 adds an opt-in [persistent connection policy](docs/DESIGN.md#persistent-connections) with a request cap and in-order pipelining.

FANG-014 adds an opt-in [compiled router](docs/DESIGN.md#compiled-pattern-routing-implemented-hosted-verification-passed) with raw path captures, nested group middleware and method-specific dispatch. The [group example](tests/consumer/group_example.rt) verifies these behaviors; existing exact-route callers do not need to migrate.

FANG-016 adds a configurable serial [standalone server](docs/DESIGN.md#serial-standalone-server-implemented-hosted-verification-passed) with cooperative stop, per-server body limits, and idle/read/write timeouts. Hosted lifecycle checks verify multiple connections, timeout behavior, limits, and stop semantics. Stop does not interrupt an active synchronous handler or promise a hard deadline.

## Quick start

A separate Rattle project can use a Fang checkout through Bazel's `local_path_override`; the tested arrangement is in [`tests/consumer/MODULE.bazel`](tests/consumer/MODULE.bazel). It requires the pinned Rattle toolchain and Bazel version documented in [status](docs/STATUS.md#rattle-baseline). There is no registry package.

The executable [`GET /healthz` example](tests/consumer/health_example.rt) creates an exact route and listener, queues a loopback request, calls `fang::serve_one_with_routes`, and checks the full response. Run it in the verified hosted environment from `tests/consumer`:

```sh
bazel test \
  --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false \
  --test_output=errors \
  //:health_example_test
```

`RATTLE_WORKSPACE` is supplied by the pinned setup-rattle action in GitHub Actions. This is a one-shot example, not a continuously running application. The [getting-started guide](docs/GETTING_STARTED.md) describes its behavior and constraints.

## Development and license

See the [project plan](PLAN.md) for the Gin-referenced feature matrix and sequenced roadmap, the [documentation index](docs/README.md) for current guides, and [CONTRIBUTING](CONTRIBUTING.md) for the hosted verification workflow.

Fang is licensed under [Apache License 2.0](LICENSE). The planned `v0.1.0` source release is not published; its hosted reproduction checks and required tag-protection prerequisite are tracked under FANG-010.
