# Status

## Current state

Fang is an experimental framework under development. Its [HTTP exchange](../src/lib.rt), [parser and serializer](../src/protocol.rt), [routing and middleware](../src/routing.rt), and consumer [health example](../tests/consumer/health_example.rt) passed the pinned Linux workflow.

- The exchange, routing, and middleware are verified but are not supported or stable application APIs.
- The [getting-started guide](GETTING_STARTED.md) covers the verified downstream health endpoint example. The example and API do not imply production suitability or API stability.
- There is no installable Fang package.
- FANG-028 is complete. The [App facade](../src/app.rt), [consumer regressions](../tests/consumer/app_loopback.rt), and [README example](../tests/consumer/app_example.rt) passed the hosted and extracted-archive checks in [PR #26](https://github.com/hvckfy/Rattle-Fang/pull/26/checks).
- FANG-010 implementation is in progress; publication is blocked because effective tag protection is not verified. The [source release workflow](../.github/workflows/release.yml) targets `v0.1.0`; its [hosted reproduction procedure](../CONTRIBUTING.md#reproduce-the-source-release) distinguishes PR checks from verification of the published assets. No release tag has been pushed.
- Fang has a verified serial standalone server with cooperative stop, configured body limits, and I/O timeouts. It is not production-ready or recommended for deployment.
- FANG-017 is complete. The [context probe](../tests/consumer/context_probe.rt), borrowed-capture rejection, [context exchanges](../tests/consumer/context_loopback.rt), and [abort test](../tests/consumer/context_panic.rt) passed the hosted consumer checks. Existing route and server APIs remain available; adopting contextual routes is opt-in.
- FANG-018 is complete. The [scoped middleware and policy tests](../tests/consumer/context_loopback.rt) passed the hosted consumer and exchange checks; extracted-archive reproduction passed as well. The additive layers and error policies apply to compiled routing; exact-route behavior remains unchanged and panics are not recovered.
- FANG-019 is complete. The [concurrent lifecycle tests](../tests/consumer/standalone_server.rt) and injected fatal-accept test passed on hosted Linux, as did source-archive reproduction. Worker count and FIFO capacity are bounded; overload closes the accepted socket. The drain cutoff limits queued work starts, not completion of active exchanges or synchronous callbacks.
- FANG-034 adds [`Request::cookies()`](DESIGN.md#routing-and-handlers-implemented-api-not-stable), bounded access to request cookies, and an [in-process consumer](../tests/consumer/cookie_example.rt); hosted verification is pending. Fang provides no session or signing support.
- FANG-034 is in progress. The in-process [`testing::exchange` API](DESIGN.md#testing-support-unstable-api) passed exact-head hosted checks on PR #64 at `7abcf07e06086244639de914a940284cddfb4783`. PR #65 adds `Status` values 201, 202, 401, 403, 409, 422, 429 and 503, and fixed redacted `ApplicationError` responses for 403, 409, 422, 429 and 503; exact-head hosted checks, including extracted-archive reproduction, passed on PR #65 at `bf307c70b19db8e9fed59020fed47a64fe6c1565`, merged as `658efc4ff8eb1231f69b3b1c72bb333a26aa7159`. Typed binding, schema validation, and typed object codecs remain planned.
- FANG-034 also includes [`Request::query_u64(name)`](DESIGN.md#routing-and-handlers-implemented-api-not-stable), a checked conversion of one query value to `u64`, and its [in-process consumer](../tests/consumer/query_integer_example.rt). Hosted verification is recorded on the pull request.
- FANG-022 is in progress. `App::enable_nosniff()` opts into one fixed `X-Content-Type-Options: nosniff` field on normal and early matched-route responses. Exact-head consumer and extracted-archive checks passed on PR #42 at `c6918b9802fe4f5193d10d894d33ff37671c8401`. `App::enable_cors(policy)` opts into a router-wide [CORS policy](DESIGN.md#cross-origin-resource-sharing-implemented-hosted-verification-pending) with preflight handling; its [consumer example](../tests/consumer/cors_example.rt) and proof are implemented, and hosted verification is pending. The [router-local request ID policy](DESIGN.md#application-setup) and its [consumer test](../tests/consumer/request_id_example.rt) await hosted verification. `App::enable_referrer_policy(policy)` opts into one [`Referrer-Policy`](DESIGN.md#application-setup) field on the same responses as `nosniff`; its [consumer example](../tests/consumer/referrer_policy_example.rt) is implemented, and hosted verification is pending. Logging, rate limiting, proxy trust, and other security policies are not implemented.
- FANG-024 is in progress. The [attachment constructor](DESIGN.md#in-memory-attachments) and [downstream wire tests](../tests/consumer/attachment_example.rt) are implemented; hosted verification is pending. Rooted file serving and templates remain Planned.

Upstream [Rattle](https://github.com/anthropics/rattle) is a research preview and warns against using it for production use cases.

Documentation validation is implemented. The [documentation validation workflow](../.github/workflows/docs.yml) runs on pull requests and pushes to `master` using the standard GitHub-hosted `ubuntu-24.04` runner. It runs the [path and fragment fixtures](../scripts/test-check-docs.py), the [CI path-classifier fixtures](../scripts/test-classify-ci-changes.py), and the [Markdown checker](../scripts/check-docs.py), which verifies exact-case repository links, heading fragments, final newlines, and trailing whitespace without fetching external links. It does not run the Rattle toolchain.

### Exchange verification scope

The verified FANG-005 implementation accepts one bodyless origin-form GET per connection. It supports HTTP/1.0 or HTTP/1.1, a 2 KiB request line and 8 KiB head (including delimiters), at most 32 fields, and a 64 KiB response body ceiling. It validates Host authorities against a narrow DNS-style grammar, rejects ambiguous framing and malformed input, and preserves request-target bytes. Success uses the request version and fixed body `OK\n`; rejection uses fixed HTTP/1.0 400 with body `Bad Request\n` and never reflects input. Responses include exact `Content-Length` and `Connection: close`.

The read and write budgets are five seconds each, measured from accept return and response preparation respectively. Neither bounds listener accept or future handler execution. Incomplete EOF, timeout, and transport failure close the connection without a response; a write failure can leave a partial response. The exchange does not drain trailing bytes, so clients must not send a body or pipeline requests. These behaviors passed the [remote exchange checks](https://github.com/hvckfy/Rattle-Fang/actions/runs/50554801370); they are not deployment guarantees.

### Checkout-based consumer verification

FANG-006 is complete. The [consumer fixture](../tests/consumer/MODULE.bazel) is a separate Bazel root module inside the Fang checkout. It declares `fang` and `rattle` dependencies and resolves `fang` to the checkout through `local_path_override` at `../..`, relative to the consumer root. For a project outside the Fang checkout, set the override path to the Fang checkout instead. The [consumer target](../tests/consumer/BUILD.bazel) depends on `@fang//:fang` and `@rattle//library/std`.

The [consumer CI job](../.github/workflows/exchange.yml) uses the [pinned Rattle setup](#rattle-baseline) on GitHub-hosted `ubuntu-24.04`. The setup provides `RATTLE_WORKSPACE`, the absolute path to the pinned checkout's `rattle/` module with the verified prebuilt compiler. From the Fang checkout, the build steps are:

```sh
cd tests/consumer
bazel --version # Must report bazel 9.3.1.
bazel build --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:consumer
test -f bazel-bin/consumer
test -x bazel-bin/consumer
```

The override supplies Rattle to both the consumer and Fang; neither Fang nor Rattle needs a registry entry. Bazel may still fetch upstream build dependencies. The [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50556081441/job/155995677141) builds with proofs enabled and checks the executable without running it. The [consumer source](../tests/consumer/src/main.rt) binds an IPv4 loopback listener on an ephemeral port and calls `fang::serve_one`, which waits for a connection. This check covers dependency resolution and building, not HTTP runtime behavior, installation, or API stability.

### Consumer routing verification

FANG-007 is complete. A separate [consumer loopback test](../tests/consumer/routing.rt) registers ordered method-and-path routes, sends requests to `serve_one_with_routes`, and checks the response bytes. It covers handler data and responses, first-match precedence, unmatched routes, HEAD response framing, CONNECT rejection, invalid framing, and constructor limits. The proof-enabled [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359664/job/156006136016) and [exchange job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359664/job/156006136243) passed; PR #8 merged as `aa62d5f20c7dc431edde0892a99bc438736e107e`.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false --test_output=errors //:routing_loopback_test
```

Run this target from `tests/consumer` on the approved hosted runner. See [routing and handlers](DESIGN.md#routing-and-handlers-implemented-api-not-stable) for the verified, non-stable contract. The blocking FANG-006 binary remains a build-only check.

FANG-008 is complete. The same consumer target exercises [middleware and error handling](DESIGN.md#middleware-and-error-handling-implemented-api-not-stable). It checks ordered short-circuiting, dispatch after all callbacks continue, and exact 500 response bytes for middleware and handler failures, including HEAD framing and omission of application labels and query data. The [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359664/job/156006136016) and [documentation job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359635/job/156006135772) passed.

### Example verification

FANG-009 is complete. The [getting-started example](../tests/consumer/health_example.rt) runs as `//:health_example_test` from `tests/consumer`, binds only IPv4 loopback, and asserts the complete response from one routed request. The [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50560839371/job/156010804541) passed this execution alongside the routing and middleware checks. The [getting-started guide](GETTING_STARTED.md) documents the exact command and the blocking, one-connection behavior.

## Rattle baseline

The [pinned upstream README](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/README.md) lists x86-64 Linux, AVX2, 16 GiB of RAM, about 10 GB of disk, network access, GCC, and Bazelisk as prerequisites for getting started. The 32 GiB requirement and the four-to-six-hour estimate on 12 cores describe building the compiler from source, not running the prebuilt compiler. The baseline compile and run have passed on standard GitHub-hosted `ubuntu-24.04`.

The [Rattle baseline workflow](../.github/workflows/rattle-baseline.yml) pins [`CS21B043/setup-rattle` at `904e1c6fca6a3562a1964d2b281451dd12ba0316`](https://github.com/CS21B043/setup-rattle/blob/904e1c6fca6a3562a1964d2b281451dd12ba0316/action.yml) and selects upstream Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`. The action installs the compiler from the [unofficial `rattle-3237c1496` release](https://github.com/CS21B043/rattle-bench/releases/tag/rattle-3237c1496), whose tag points to [rattle-bench commit `d21b3b83f40ebed8be336708bba34515d7056074`](https://github.com/CS21B043/rattle-bench/commit/d21b3b83f40ebed8be336708bba34515d7056074). It checks the archive SHA-256 before extraction and the compiler SHA-256 before use:

- `rattle-3237c1496-x86_64-linux.tar.zst`: `05c736b843a8db2713e532f3c047bb35ba4d3f7d05e24341dc5c36dc4b74af8d`
- `rattle` executable: `f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0`

The publisher reports that the last two bootstrap stages match byte for byte, and the executable digest matches a separately reported build. The checksum checks verify byte identity against the pinned values; the publisher's build has no verified signature or Anthropic endorsement.

On pull requests, the workflow classifies changed paths and runs these expensive checks when the Rattle baseline workflow itself changes; if classification is unavailable or invalid, it runs them as a fail-safe. It then runs `echo hello | bazel run //tests/programs/cat` and `bazel test //tests/library/net:sockets_test` in the matching upstream source workspace, which [pins Bazel to `9.3.1`](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/.bazelversion). The first compiles and runs the upstream program and requires an exact `hello` line on standard output; the second compiles and runs the upstream TCP loopback test with proofs enabled. The target is declared as a loopback `program_test` in the [network test BUILD file](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/tests/library/net/BUILD.bazel); `program_test` uses `rattle_binary` without disabling proofs, and the [`proved` attribute defaults to `true`](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/bazel/proofs.bzl). The workflow pins 16 GiB of swap because proving the standard library can exceed 16 GiB of RAM. It does not bootstrap the compiler or cache Bazel proofs across runs.

The [baseline run](https://github.com/hvckfy/Rattle-Fang/actions/runs/50547399952) passed on `ubuntu-24.04`: the installer verified both pinned hashes, and the upstream `cat` target compiled and ran with the expected output. The [documentation run](https://github.com/hvckfy/Rattle-Fang/actions/runs/50547400055) also passed. PR #3 merged as `3e06a2fa9f3831c3aac6e3187c929fa2a93a7b66`. Future Rattle checks use the same pinned installer; CI does not bootstrap the compiler. This baseline does not build Fang.

## HTTP runtime prerequisites

FANG-004 is complete. The selected upstream [`std::net` implementation](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/third_party/rust/std/src/net/tcp.rt) includes blocking TCP listener/stream APIs, and its [socket options](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/third_party/rust/std/src/net/socket/options.rt) include per-call timeouts. The [network test target](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/tests/library/net/BUILD.bazel) is marked for loopback, and the baseline workflow runs it with proofs enabled. This verifies TCP toolchain support only, not Fang HTTP behavior or resource bounds. Rattle's [guide](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md) documents unconfined I/O and warns that verified programs can still block, run forever, or exceed resource bounds; Fang must enforce protocol limits explicitly.

## Filesystem path safety

FANG-024's filesystem-backed serving is blocked at pinned Rattle revision [`3237c1496bb7566637d2bacf51c67d8c984d4e56`](https://github.com/anthropics/rattle/commit/3237c1496bb7566637d2bacf51c67d8c984d4e56). The current contracts do not establish that a requested file is beneath a trusted root or that opening it for reading cannot first block on or touch a special file.

- [`File::open` and `OpenOptions::open`](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/third_party/rust/std/src/fs/file.rt#L29-L73) use path-based `openat(AT_FDCWD, ...)`; the [open contract](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/specs/System/Fs/Clauses.antt#L40-L46) does not establish root confinement. [`canonicalize`](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/third_party/rust/std/src/fs/links.rt#L87-L115) separately reads links and metadata before returning a path; a later open can race with replacement of the root, an ancestor, or the target.
- The [Linux `openat2` wrapper](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/os/linux.rt#L196-L218) and its [signature and wrapper proofs](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/proofs/System/Linux/Wrappers.antt#L541-L604) establish call shape and descriptor behavior, not resolution beneath a directory or symlink/mount policy.
- [`File::metadata`](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/third_party/rust/std/src/fs/file.rt#L95-L118) can inspect the opened descriptor, but this is too late to prevent the open itself from blocking on a FIFO or touching a device. Rattle's [threat-model details](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/THREAT_MODEL_DETAILS.md#L240-L246) explicitly exclude attempts to open special files. Descriptor ownership and `st_nlink` do not establish that an object came from an authorized publication tree; hard links can name an inode from outside it.

Do not use a pathname-prefix check, pre-open metadata check, nonblocking flag, or successful runner probe as a confinement guarantee. Reopen rooted serving only with a contract or verified wrapper that anchors lookup to a retained directory object, fails closed on unsupported resolution, and provides a safe regular-file handle without first opening a special file. Any operator-controlled publication-tree, permissions, writer, or mount policy remains an explicit deployment assumption until separately established. HTML-text escaping is independent of filesystem access and does not complete FANG-024.

## Transport integration evaluation

FANG-026 is complete as a feasibility decision. Fang does not implement native TLS, HTTP/2, or WebSockets at pinned Rattle revision [`3237c1496bb7566637d2bacf51c67d8c984d4e56`](https://github.com/anthropics/rattle/commit/3237c1496bb7566637d2bacf51c67d8c984d4e56). This is a decision to defer integrations, not a claim that the protocols are impossible to support in a future toolchain or as separately managed deployment components.

- **TLS:** The pinned [`std` module list](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/lib.rt) has no TLS implementation. An in-process foreign library would cross an ABI boundary for handshake, certificate and peer-identity policy, key lifecycle, and transport I/O. Rattle's [FFI ABI contract](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/compiler/backend/abi/ffi/README.md#with-a-verdict) does not by itself prove the linked foreign implementation. Reopen this evaluation only with an approved dependency and trust model, explicit ownership of socket and TLS state, bounded handshake and shutdown, and independently reviewed hosted interoperability and rejection tests.
- **HTTP/2:** The pinned standard library has no HTTP/2 implementation. Fang's [exchange](../src/lib.rt) and [protocol serializer](../src/protocol.rt) process complete HTTP/1 requests and responses; Fang has no multiplexed stream ownership, flow-control, per-stream cancellation, or HTTP/2 header-limit model. Reopen only after defining those resource and lifecycle contracts and passing hosted end-to-end interoperability checks; verify ALPN if TLS is also introduced.
- **WebSockets:** The pinned [`std::net` module](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/lib.rt) has no WebSocket implementation. Fang rejects request `Upgrade` and reserves response upgrade headers in its [protocol handling](../src/protocol.rt); its [exchange lifecycle](../src/lib.rt) owns both the socket and unread buffered bytes and does not transfer either to an upgraded session. Reopen only with explicit one-time socket and buffer handoff, bounded frame and message handling, and hosted upgrade, close, disconnect, and shutdown tests.

No third-party candidate dependency was selected or reviewed, and no interoperability prototype was built. The existing HTTP/1, proof, and API limitations remain unchanged.

## Completed

| Item | Evidence |
| --- | --- |
| Documentation scaffold | The repository contains the [README](../README.md), [plan](../PLAN.md), this status page, [design direction](DESIGN.md), [docs index](README.md), [project standards](../AGENTS.md), [contributor guide](../CONTRIBUTING.md), and [Claude instruction pointer](../CLAUDE.md). |
| Documentation validation | The repository contains the [documentation validation workflow](../.github/workflows/docs.yml), [Markdown checker](../scripts/check-docs.py), [path and fragment fixtures](../scripts/test-check-docs.py), [CI path-classifier fixtures](../scripts/test-classify-ci-changes.py), and [contributor instructions](../CONTRIBUTING.md). Remote Linux CI passes these checks on pull requests and on `master`. |
| HTTP runtime prerequisites | The pinned upstream TCP loopback test compiles with proof checks and passes in the baseline workflow. |
| Separate Rattle consumer | The proof-enabled [consumer build](https://github.com/hvckfy/Rattle-Fang/actions/runs/50556081441/job/155995677141) links a program against the checkout-based Fang module and verifies the executable without running it. |
| Routing and middleware | The proof-enabled [dependent consumer tests](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359664/job/156006136016) pass matched/unmatched routing, method/path behavior, middleware ordering, safe errors, and HEAD framing. |
| Getting-started example | The [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50560839371/job/156010804541) executes the health endpoint example and verifies exact HTTP response bytes. |
| Request-scoped values and typed application errors | PR #17's [proof-enabled consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50589414227/job/156099813045) and [exchange job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50589414227/job/156099813401) verify owned captures, per-request values, contextual routing, fixed redacted errors, panic limitations, and exact response framing. The [archive reproduction job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50589414242/job/156099946392) also passed. PR #17 merged as `4081bf20209402b476d67a5066fde29120dcb07a`. |
| Scoped middleware and configurable error policies | PR #19's [proof-enabled consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50594423753/job/156115175288) and [exchange job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50594423753/job/156115175465) verify scoped callback order, reverse finalization, fixed/default and customized error responses, parser bypass, and response-cap fallback. The [archive reproduction job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50594423697/job/156115214720) passed. PR #19 merged as `510da0319edbba448a4c500d5928768ed0acacde`. |

## Planned

The [project plan](../PLAN.md) defines the sequence:

- Complete: bounded HTTP exchange in Rattle (FANG-005).
- Complete: checkout-based consumer verification (FANG-006).
- Complete: method-and-path routing and handler responses (FANG-007).
- Complete: middleware and recoverable request errors (FANG-008).
- Complete: executable example and getting-started guide (FANG-009).
- In progress, publication blocked: a reproducible source-only `v0.1.0` release under the owner-approved Apache-2.0 license (FANG-010); the exact external prerequisite is an effective rule that restricts tag creation and prevents updates/deletion, including bypasses.
- Complete: bounded fixed-length request bodies (FANG-012); exact-head hosted checks passed.
- Complete: request metadata and safe response helpers (FANG-013); exact-head hosted checks passed.
- Complete: FANG-014's [compiled router](DESIGN.md#compiled-pattern-routing-implemented-hosted-verification-passed); exact-head hosted checks passed, including root `//:protocol_test` and downstream `//:group_example_test`.
- Complete: [bounded JSON validation and string helpers](DESIGN.md#bounded-json-implemented-hosted-verification-passed) (FANG-015); exact-head hosted checks passed.
- In progress: [bounded root-object field access](DESIGN.md#json-object-field-access-hosted-verification-passed) and a routing consumer that validates a required string (FANG-034). The first increment passed exact-head hosted checks; typed object binding remains unimplemented.
- In progress: `JsonText::field_i64` [converts one root member to `i64`](DESIGN.md#json-object-field-access-hosted-verification-passed) without rounding and separates lookup, type, syntax and range errors (FANG-034). Unit and routing-consumer tests cover both endpoints; hosted verification of this increment is pending.
- In progress: FANG-034 adds a [concurrent REST consumer example and test command](DESIGN.md#rest-consumer-example) for JSON string roots. Object-field binding and typed serialization remain unimplemented.
- Complete: [serial standalone server](DESIGN.md#serial-standalone-server-implemented-hosted-verification-passed) with cooperative stop, configured limits, and timeouts (FANG-016); exact-head hosted checks passed, including downstream lifecycle and extracted-archive reproduction.
- Complete: [bounded concurrent serving and shutdown](DESIGN.md#bounded-concurrent-server) (FANG-019); exact-head hosted checks and archive reproduction passed.
- Complete: request-scoped values and typed application errors (FANG-017); exact-head hosted checks and archive reproduction passed.
- Complete: scoped middleware and configurable error policies (FANG-018); exact-head hosted checks and archive reproduction passed. In progress: opt-in matched-route `nosniff` response policy (FANG-022); exact-wire consumer and archive checks passed on PR #42 at `c6918b9802fe4f5193d10d894d33ff37671c8401`. In progress: opt-in router-wide CORS and matched-route request ID policies (FANG-022); hosted checks are pending.
- Complete: opt-in [persistent HTTP/1 connections](DESIGN.md#persistent-connections) with a per-connection cap and in-order pipelining (FANG-020); [PR #23 checks](https://github.com/hvckfy/Rattle-Fang/pull/23/checks) passed.
- Complete: [bounded HTTP/1.1 chunked decoding](DESIGN.md#chunked-request-bodies) for routed requests (FANG-021); root, consumer, and extracted-archive checks passed on PR #29, merged as `6ab9f3c83c16c5710303172bb963fabdcf5ca9c2`. This change does not add streaming, trailers, or additional transfer codings.
- In progress: FANG-025 adds bounded URL-encoded body decoding through `Request::form_pairs()`. Multipart, filesystem destinations and upload cleanup remain Planned.
- Planned: streaming/SSE (FANG-023). FANG-024 remains in progress: its bounded ordinary HTML text escaping helper is implemented, and exact-head hosted checks passed on PR #53 at `5d901d12037a92af5a5324a5a71991fa22648538` (see [design](DESIGN.md#bounded-html-text-escaping-implemented-hosted-verification-passed)); rooted file serving and templates are blocked by the [pinned filesystem path contracts](#filesystem-path-safety).
- Complete: the reproducible Fang-versus-Gin routine baseline (FANG-027) and extended matrix (FANG-029) passed on hosted Linux at Fang commit `6cfd1966e0ea8b962b177dda29c8ef8bee654af5`; see the [verified measurements, artifacts, and limitations](benchmarks.md#latest-verified-results). Separate pre-poll and optimized runs used different CPU models, so they do not establish a controlled before/after speedup.
- In progress: FANG-030 investigates high-variance, low-CPU samples in several 256- and 1,024-client workloads, including plaintext new-TCP and JSON keep-alive/new-TCP. The follow-up extended run at `021d9e65c01b23b82e0d33039f06f2e167510520` passed with zero request errors but used a different runner and revision; its results are not merged into the published comparison table. No cause or production fix is claimed. Further scheduling work remains in FANG-031.
- Complete: the [high-level App API](GETTING_STARTED.md) (FANG-028); exact-head hosted checks passed.
- Complete: configurable concurrent serving through the high-level App API (FANG-033); exact-head hosted checks and source-archive reproduction passed on PR #36.

See the [Gin-referenced feature-parity matrix and acceptance criteria](../PLAN.md#framework-feature-parity-matrix). Planned items are not current capabilities; they become implemented only after the required hosted checks pass.
