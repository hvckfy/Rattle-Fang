# Status

## Current state

Fang is experimental, with a proof-enabled bounded HTTP/1 implementation on pinned Linux. Its current default branch contains development beyond the published source-only MVP. The public API remains unstable, and upstream Rattle warns against production use. Proof-enabled builds check declared Rattle contracts and typing; they do not prove every feature's protocol correctness, deployment safety, kernel behavior or foreign libraries.

### Release and installation

- [Fang v0.1.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.1.0) is published at `d12737fd7f55afa8113f3f9aee2f41bcd21e346a`, with a source archive and SHA-256 manifest. The [publication run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51128261655) completed package, reproduce and publish. The [independent reproduction](https://github.com/hvckfy/Rattle-Fang/actions/runs/51137249412) verified both published assets; its publish job was intentionally skipped. FANG-010 and #120 are complete.
- The [checkout-based consumer](../tests/consumer/MODULE.bazel) is the verified installation mechanism. A [community registry entry](https://github.com/papaonlegs/rattle-registry/pull/106) has been proposed, but registry publication is not confirmed. No executable or compiler is included in the Fang release.
- The current [release milestones](../PLAN.md#release-milestones) are issue-gated plans, not tags or release promises. Default-branch modules and documentation can differ from the tagged MVP.

### Verified current features on master

| Area | Implemented behavior and limits |
| --- | --- |
| HTTP/1 | Bounded framing and Host validation; fixed-length and bounded chunked bodies; exact and compiled routing, path captures, nested groups; opt-in persistent connections and in-order pipelining. [Design](DESIGN.md#core-http-exchange-implemented). |
| Server | Serial and opt-in bounded concurrent serving, idle connections without workers, fixed/adaptive workers, configured limits and cooperative drain. Blocking synchronous handlers are not interruptible. [Server reference](DESIGN.md#bounded-concurrent-server). |
| Input and responses | Typed request metadata, query/cookies/form/multipart input, bounded JSON text, typed record and nested JSON, integer/text conversion, redacted errors, response metadata, MIME names, attachment bytes and HTML text escaping. [Input reference](DESIGN.md#request-input). |
| Middleware | Scoped pre/post steps, configurable errors, request-local typed values, CORS, request IDs, nosniff, Referrer-Policy and trusted proxy client address; not authentication/session security. [Application reference](DESIGN.md#application-setup). |
| Owned continuations | Opt-in one-shot timer or owned nonblocking readable TCP source can park a bounded response in the fixed concurrent server, releasing the worker until readiness. [Contract and measured comparison](ASYNC_HANDLERS.md); historical [300-sample wait/mixed run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51148501469) and final [384-sample ordinary regression](https://github.com/hvckfy/Rattle-Fang/actions/runs/51157463293) passed on their respective exact revisions. #243 completed. Not a general Future executor, and no deferred serving in serial, adaptive or buffered HTTPS. |
| Streaming and WebSockets | Route-specific body reading, synchronous chunked response streams/SSE and bounded concurrent WebSocket sessions with parked idle connections. [Streaming](DESIGN.md#streaming-and-server-sent-events), [WebSockets](DESIGN.md#websocket-upgrades). WSS and arbitrary async callbacks are not claimed. |
| HTTPS | Independently versioned [buffered HTTP/1 pilot](../packages/fang-https-openssl/README.md), one exchange per connection; separate [outbound TLS adapter](../packages/fang-tls-openssl/README.md). Core Fang remains TLS-free. [Hardened hosted run 51146879894](https://github.com/hvckfy/Rattle-Fang/actions/runs/51146879894) passed conditional verdict and 25 actual TLS connections on exact `97d23ae1`. Persistence, TLS streams, WSS and HTTP/2 are not implemented in the merged pilot. |
| Redis / Valkey | [Native RESP2 client](../packages/fang-redis/README.md) with bounded pipelines and pool, and [authenticated TLS](../packages/fang-redis/tls/README.md). [Real Redis 7.2.17 / Valkey 8.0.14 TLS tests](https://github.com/hvckfy/Rattle-Fang/actions/runs/51143362959) passed on exact `a01870e`; #264 completed. |
| PostgreSQL | [Native typed client](../packages/fang-postgres/README.md) with explicit local trust-only transport, and [secure optional TLS/SCRAM module](../packages/fang-postgres-secure/README.md); [real PostgreSQL 17.6 TLS/SCRAM and pool tests](https://github.com/hvckfy/Rattle-Fang/actions/runs/51143413559) passed on exact `aebda9e` with OpenSSL packages `3.0.13-0ubuntu3.18`; #261 completed. |
| NATS / JetStream | [Native client and durable pull API](../packages/fang-nats/README.md) and [authenticated TLS-first](../packages/fang-nats/tls/README.md). Real pinned NATS 2.14.11 native, durable ACK/NAK/redelivery, ownership rejection and independent Fang app consumer passed [run 51155626317](https://github.com/hvckfy/Rattle-Fang/actions/runs/51155626317); real authenticated TLS-first Core and durable pull/ACK passed [run 51155626335](https://github.com/hvckfy/Rattle-Fang/actions/runs/51155626335), both on exact `0558e107`. #265 completed; no exactly-once claim. |
| Diagnostics | [Optional profiler](../tools/fang-prof/README.md), [HTTP comparison](benchmarks.md) and [WebSocket comparison](../benchmarks/websocket/README.md) tooling; no core runtime dependency. [Profiler run 51134177293](https://github.com/hvckfy/Rattle-Fang/actions/runs/51134177293) and [matched WebSocket run 51144486384](https://github.com/hvckfy/Rattle-Fang/actions/runs/51144486384) passed. Results apply only to the documented revisions, configurations and hosts. |

The optional backend modules use their own version declarations and remain independent of the default Fang target. The optional OpenSSL dependencies use the security-fixed [shared installer](../packages/fang-tls-openssl/ci/install-openssl.sh), conditional foreign verdicts and real service fixtures. The package checks do not claim cryptographic security proofs or production certification.

Documentation validation runs on approved GitHub-hosted Ubuntu Linux. It checks [path and fragment fixtures](../scripts/test-check-docs.py), the [CI path classifier](../scripts/test-classify-ci-changes.py), exact-case links, headings, whitespace and final newlines. The [website workflow](../.github/workflows/docs-site.yml) stages the canonical Markdown. These checks complement, rather than replace, the proof-enabled executable and archive gates.

### Historical verification notes

The following subsections record the earlier increments and their exact verification scope. They are not descriptions of every later server entry point.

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

FANG-026 evaluates transport integration at pinned Rattle revision [`3237c1496bb7566637d2bacf51c67d8c984d4e56`](https://github.com/anthropics/rattle/commit/3237c1496bb7566637d2bacf51c67d8c984d4e56). Fang implements explicit bounded WebSocket upgrades over HTTP/1.1 in the concurrent server. A separate optional buffered HTTPS pilot exists; HTTP/2 remains deferred.

- **TLS:** The pinned [`std` module list](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/lib.rt) has no TLS implementation. An in-process foreign library would cross an ABI boundary for handshake, certificate and peer-identity policy, key lifecycle, and transport I/O. Rattle's [FFI ABI contract](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/compiler/backend/abi/ffi/README.md#with-a-verdict) does not by itself prove the linked foreign implementation. The [reopened HTTPS evaluation](HTTPS_EVALUATION.md) records maintained options, the selected optional server-side OpenSSL boundary, certificate lifecycle, and security gates. The [optional OpenSSL HTTPS package](../packages/fang-https-openssl/README.md) implements one bounded buffered HTTP/1 exchange per TLS connection; its [initial hosted run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51143598345) passed 24 actual TLS connections and a conditional verdict build. The outbound client adapter does not provide serving. Ordinary Fang is TLS-free; persistence, streaming, WSS and HTTP/2 over TLS are unsupported. New revisions require exact-head verification.
- **HTTP/2:** The pinned standard library has no HTTP/2 implementation. Fang's [exchange](../src/lib.rt) and [protocol serializer](../src/protocol.rt) process complete HTTP/1 requests and responses; Fang has no multiplexed stream ownership, flow-control, per-stream cancellation, or HTTP/2 header-limit model. The [HTTP/2 and gRPC evaluation](HTTP2_EVALUATION.md) proposes those contracts, a separate cleartext listener and staged implementation; hosted end-to-end interoperability checks are still required before support is claimed, including ALPN for encrypted HTTP/2.
- **WebSockets:** The pinned [`std::net` module](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/lib.rt) has no WebSocket implementation. Fang supplies [explicit WebSocket upgrade and session handling](DESIGN.md#websocket-upgrades) without an added runtime dependency: one-time socket/buffer handoff, masking and bounded fragmentation, UTF-8/control frames, explicit origin policy, send backpressure, admission and idle limits, and cooperative stop. The [independent hosted conformance result](https://github.com/hvckfy/Rattle-Fang/actions/runs/51096996107) at `a8a7f94e3e2e3c4070b61cc85b71b53f907aea4e` passed 243 selected Autobahn cases with 3 informational, zero non-strict/failed outcomes, and the 64/256/1,024-session diagnostic. TLS (`wss`), extensions and subprotocol negotiation, unselected conformance cases, and arbitrary asynchronous callbacks are not claimed.

The WebSocket test suite is a pinned CI-only dependency; Fang adds no runtime transport dependency. The HTTP/1, proof, and unstable API limitations continue to apply.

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

The [project plan](../PLAN.md#release-milestones) defines the next issue-gated releases and the remaining task-level requirements. Existing increments are described above; an unfinished roadmap item does not make its completed slices unavailable.

- General arbitrary asynchronous handlers and deadlines/cancellation for arbitrary active callbacks remain unimplemented; explicit handler cancellation/deadline work is tracked in [#212](https://github.com/hvckfy/Rattle-Fang/issues/212). The separate verified [owned continuation API](ASYNC_HANDLERS.md) covers only pending one-shot timer and readable-TCP response drafts in the fixed concurrent server.
- Reusable persistent HTTPS is tracked in [#287](https://github.com/hvckfy/Rattle-Fang/issues/287). Native HTTP/2 and gRPC are proposed in [the transport evaluation](HTTP2_EVALUATION.md); neither HTTP/2 nor HTTP/3 is implemented.
- Filesystem destinations, upload cleanup, rooted regular-file serving, and templates remain incomplete; see [filesystem path safety](#filesystem-path-safety).
- Authentication/session facilities, operational middleware beyond implemented policies, and additional REST/binding conveniences remain subject to roadmap acceptance.
- Generalized later-version source publication is implemented in [#258](https://github.com/hvckfy/Rattle-Fang/pull/258), but no subsequent source release or independent tag reproduction is claimed. [#255](https://github.com/hvckfy/Rattle-Fang/issues/255) remains open until that real release evidence exists.

Use the [benchmark evidence](benchmarks.md), not unpublished results or draft pull requests, when making performance claims. See the [feature-parity matrix and acceptance criteria](../PLAN.md#framework-feature-parity-matrix) for the full backlog.
