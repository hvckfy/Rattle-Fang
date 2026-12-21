# Fang project plan

This is the canonical roadmap for Fang. See [Status](docs/STATUS.md) for what exists and [Design direction](docs/DESIGN.md) for planned capabilities. The [project standards](AGENTS.md) apply to every phase.

## Task status

Use [GitHub Issues](https://github.com/hvckfy/Rattle-Fang/issues) to see who is working on each part of a roadmap item. [Claim a task](CONTRIBUTING.md#claim-a-task) before implementation. Closing one issue only completes the scope described in that issue.

Each task has a stable ID. Keep unfinished requirements in this plan and leave tasks unchecked until Done. Use Planned for work not started, In progress for active work, Blocked when a specific missing prerequisite prevents the next necessary action, and Unsupported only when pinned upstream evidence establishes a technical limitation. Record the evidence and exact blocker, and continue independent work. Mark a task Done only when its acceptance criteria, required implementation, tests, and documentation are complete, and any remote Linux CI checks required by that task have passed.

## MVP

The minimum viable product is Planned. It is the smallest Fang release with which a Rattle developer can build and run a minimal HTTP application. It must meet these conditions:

- A Rattle project can depend on Fang and build against it using a mechanism verified against the selected upstream version. A package registry is not a prerequisite.
- The application can start an HTTP server, route requests, and return responses from Rattle handlers. It can compose shared request processing and handle failures explicitly.
- Remote Linux CI tests the supported surface and exercises at least one realistic example application.
- A short getting-started guide covers only verified behavior, including relevant limitations.
- A tagged release can be reproduced from remote Linux CI alone.

## Tasks

### Phase 0: Documentation scaffold

- [x] **FANG-001: Establish the documentation scaffold** — Done
  - **Objective:** Define the project scope, standards, and contribution process.
  - **Scope:** Repository documentation only.
  - **Dependencies:** Existing scaffold and confirmed project requirements.
  - **Deliverables:** README, plan, project standards, Claude instruction pointer, contributor guide, docs index, status, and design direction.
  - **Acceptance:** Inspect the scaffold for the listed documents, exact-case links, and separation of current facts from planned work. Confirm the scaffold adds no source, build configuration, or workflow. Remote CI is not required for this documentation scaffold.

### Phase 1: Remote Linux CI baseline

Complete this phase before adding any Fang source or build configuration. The baseline workflow must not depend on either.

- [x] **FANG-011: Validate repository documentation on Linux** — Done
  - **Objective:** Catch broken documentation links before merge.
  - **Scope:** Documentation checks only, on a standard GitHub-hosted Linux runner.
  - **Dependencies:** FANG-001.
  - **Deliverables:** A read-only [workflow](.github/workflows/docs.yml), a dependency-free Markdown checker, and [contributor instructions](CONTRIBUTING.md).
  - **Acceptance:** GitHub Actions passes the documentation checks on Linux x64. Review confirms exact-case relative paths and heading fragments are checked without fetching external links. Merge after independent review.

Documentation checks do not verify the Rattle toolchain. Pass and merge the pinned toolchain smoke check before starting Fang source.

- [x] **FANG-002: Confirm the runner and Rattle revision** — Done
  - **Objective:** Establish a verified basis for the baseline workflow.
  - **Scope:** Select an approved remote Linux runner, an upstream Rattle revision, and a prebuilt compiler for that revision.
  - **Dependencies:** FANG-001, upstream documentation for the candidate revision, and prebuilt compiler provenance.
  - **Deliverables:** The approved runner and selected revision, with platform references, installation pins, and expected SHA-256 checksums.
  - **Acceptance:** Confirm the runner approval, the prebuilt compiler's match to the selected revision, and runner support for the toolchain's documented requirements for compiling programs, not for bootstrapping the compiler.
  - **Selection:** Standard GitHub-hosted `ubuntu-24.04` (Linux x64) is approved. The [pinned Rattle revision](https://github.com/anthropics/rattle/commit/3237c1496bb7566637d2bacf51c67d8c984d4e56) and prebuilt compiler support x86-64 Linux. The compiler archive and executable hashes are pinned by the installer. See [runner requirements and toolchain provenance](docs/STATUS.md#rattle-baseline).

- [x] **FANG-003: Verify the baseline workflow** — Done
  - **Objective:** Run reproducible baseline checks before Fang implementation starts.
  - **Scope:** Configure the remote Linux workflow for the selected prebuilt toolchain without adding Fang source or build configuration.
  - **Dependencies:** FANG-002.
  - **Deliverables:** The workflow and instructions identifying the runner environment, version pins where supported, and how to add checks in later phases.
  - **Acceptance:** On the approved runner, the pinned installer verifies the prebuilt archive and compiler SHA-256 checksums. The upstream `cat` smoke program compiles and runs in the matching source workspace, reproducing `hello` on standard output. Documentation CI passes. Review confirms reproducibility, minimal permissions, no secrets, no macOS runners, and no failure bypasses. The passing baseline is merged before Fang source or Fang build configuration is added.

### Phase 2: Core HTTP runtime

- [x] **FANG-004: Verify HTTP runtime prerequisites** — Done
  - **Objective:** Define an HTTP subset that the selected toolchain can support.
  - **Scope:** Verify networking and runtime behavior against the selected Rattle revision.
  - **Dependencies:** FANG-003.
  - **Deliverables:** A documented HTTP subset with request and response limits, timeout behavior, and upstream constraints.
  - **Acceptance:** Review the subset, limits, proof constraints, and failure behavior against pinned upstream evidence. On the approved runner, compile and run the pinned upstream TCP loopback test with proofs enabled. The merged prerequisite workflow passes checksum validation, the upstream `cat` smoke, and `//tests/library/net:sockets_test` theorem/verdict checks.

- [x] **FANG-005: Implement a bounded HTTP exchange** — Done
  - **Objective:** Support a minimal HTTP request and response exchange.
  - **Scope:** Connection handling, request parsing, and response writing for the verified subset.
  - **Dependencies:** FANG-004.
  - **Deliverables:** A minimal runtime, documentation of protocol behavior and limits, and exchange and rejection tests.
  - **Acceptance:** On GitHub-hosted `ubuntu-24.04`, the proof-enabled pinned Rattle protocol and loopback targets pass, and documentation CI passes. The [exchange run](https://github.com/hvckfy/Rattle-Fang/actions/runs/50554801370), [Rattle prerequisite run](https://github.com/hvckfy/Rattle-Fang/actions/runs/50554801394), and [docs run](https://github.com/hvckfy/Rattle-Fang/actions/runs/50554801373) passed for PR #5, merged as `0eff458c2d02fbb7e6e6fe998bc73b0f134114f4`.

### Phase 3: Routing and handlers

- [x] **FANG-006: Verify consumption by a Rattle application** — Done
  - **Objective:** Make the runtime consumable by a separate Rattle project.
  - **Scope:** Verify a checkout-based Bazel build against the selected Rattle revision without requiring a Fang registry entry. HTTP runtime behavior remains in FANG-005.
  - **Dependencies:** FANG-005.
  - **Deliverables:** The [checkout-based dependency mechanism](docs/STATUS.md#checkout-based-consumer-verification) and a [separate consumer module](tests/consumer/MODULE.bazel) built by the [Linux workflow](.github/workflows/exchange.yml).
  - **Acceptance:** On GitHub-hosted `ubuntu-24.04`, the proof-enabled Bazel 9.3.1 consumer build links an executable against the Fang checkout and verifies its artifact. The [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50556081441/job/155995677141), [Rattle prerequisite run](https://github.com/hvckfy/Rattle-Fang/actions/runs/50556081465), and [docs run](https://github.com/hvckfy/Rattle-Fang/actions/runs/50556081498) passed for PR #7, merged as `48d0cbfcc4c04aeadc935632854a09a34fd8291a`.

- [x] **FANG-007: Route requests to registered handlers** — Done
  - **Objective:** Let Rattle applications respond to requests through registered handlers.
  - **Scope:** Method and path matching, handler access to request data, and response construction.
  - **Dependencies:** FANG-006.
  - **Deliverables:** Ordered exact-match routes, a [handler contract](docs/DESIGN.md#routing-and-handlers-implemented-api-not-stable), and a [dependent application loopback test](tests/consumer/routing.rt).
  - **Acceptance:** On GitHub-hosted `ubuntu-24.04`, the proof-enabled dependent consumer test verifies matched and unmatched dispatch, handler data and responses, ordering, HEAD framing, CONNECT rejection, invalid requests, and limits. The [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359664/job/156006136016), [exchange job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359664/job/156006136243), and [pinned prerequisite job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359646/job/156006136035) passed. PR #8 merged as `aa62d5f20c7dc431edde0892a99bc438736e107e`.

### Phase 4: Middleware and error handling

- [x] **FANG-008: Compose middleware and handle failures** — Done
  - **Objective:** Compose shared request processing and give failures consistent, safe defaults.
  - **Scope:** Middleware composition and ordering, explicit error handling, and safe default client-facing errors.
  - **Dependencies:** FANG-007.
  - **Deliverables:** Middleware and error handling behavior, documented guarantees and defaults, and integration and regression tests.
  - **Acceptance:** The proof-enabled [dependent consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359664/job/156006136016) verifies ordered short-circuiting, all-continue dispatch, middleware and handler failures, safe fixed 500 responses in both HTTP versions, sensitive-data omission, and HEAD framing. The [documentation job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50559359635/job/156006135772), exchange job, and pinned prerequisite job passed. PR #8 merged as `aa62d5f20c7dc431edde0892a99bc438736e107e`.

### Phase 5: Examples, guides, and release

- [x] **FANG-009: Verify the example and getting-started guide** — Done
  - **Objective:** Demonstrate the smallest usable Fang application workflow.
  - **Scope:** A realistic application and a short guide to verified behavior and its limitations.
  - **Dependencies:** FANG-008.
  - **Deliverables:** An executable example and an accurate getting-started guide.
  - **Acceptance:** On GitHub-hosted `ubuntu-24.04`, the proof-enabled consumer job executes `//:health_example_test`, which sends a loopback request through the checkout-based Fang module and asserts the exact response. The [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50560839371/job/156010804541), [exchange job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50560839371/job/156010804197), [pinned prerequisite job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50560839328/job/156010804047), and [documentation job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50560839352/job/156010804191) passed. PR #9 merged as `74ad31617bb0b3b3a7457cbf6b3067d1f316046a`.

- [ ] **FANG-010: Produce a reproducible tagged release** — In progress; publication blocked
  - **Objective:** Release the verified MVP through remote Linux CI alone.
  - **Scope:** Publish only the source archive and SHA-256 manifest for `v0.1.0`, without compiler binaries or a registry package.
  - **Dependencies:** FANG-009, the approved [Apache License 2.0](LICENSE), authorization for hosted publication of `v0.1.0`, and an active repository tag-protection rule that restricts creation to an authorized publisher and prevents the tag from being updated or deleted. Publication authorization and license approval are granted; the required protection is not verified.
  - **Deliverables:** A tagged release produced by the [hosted workflow](.github/workflows/release.yml) and [hosted reproduction instructions](CONTRIBUTING.md#reproduce-the-source-release).
  - **Acceptance:** Before tagging, complete the [release-readiness checklist](CONTRIBUTING.md#release-readiness) against the exact release commit. Remote Linux CI produces and reproduces the source archive and checksum from its tag. Review confirms all MVP conditions are met and the tag-protection prerequisite is verified.

## Framework feature-parity matrix

Gin is the functional reference; Echo, Chi, and Axum provide alternative designs and behavior. Fang does not copy their APIs. Representative sources are the [Gin API and guides](https://pkg.go.dev/github.com/gin-gonic/gin), [Echo guides and API](https://echo.labstack.com/guide/), [Chi router and middleware API](https://pkg.go.dev/github.com/go-chi/chi/v5), and [Axum API and examples](https://docs.rs/axum/latest/axum/). HTTP server behavior supplied by Go's `net/http` or Axum's Tower dependencies is identified as ecosystem support, not as functionality owned by those routers.

| Capability | Representative framework behavior | Fang state and roadmap |
| --- | --- | --- |
| Server and protocol | Gin `Engine.Run`/TLS; Echo `Start`/`Shutdown`; Chi implements `net/http.Handler`; Axum `serve` supports configured HTTP transports. | **Implemented:** bounded HTTP/1 subset, fixed-length and bounded chunked request bodies, configurable serial and opt-in bounded concurrent servers with cooperative drain, opt-in persistence, and bounded listener-poll scheduling hints (FANG-016, FANG-019–021, FANG-031). TLS/HTTP/2/3 are not implemented; evaluate supported integrations in FANG-026. |
| Routing | Gin and Echo groups and parameters; Chi `Group`, `Route`, `Mount`; Axum captures, nesting, merge, and fallbacks. | **Implemented:** legacy ordered exact routes and opt-in compiled patterns, captures, groups, precedence, conflicts, and 404/405/`Allow` behavior (FANG-014). |
| Application composition | Gin's `Engine` combines method helpers, groups, middleware and startup; Echo's `Echo` offers a concise route-registration and server-start surface. | **Implemented:** [App](docs/DESIGN.md#application-setup) composes Fang's compiled router and server with common method helpers, existing route groups, ordered middleware, bounded response conveniences, and loopback startup (FANG-028). |
| Request and response | Gin/Echo contexts expose request data and response helpers; Chi composes standard request/response types; Axum uses extractors and `IntoResponse`. | **Implemented:** read-only method, target, and path; bounded request/response bodies; request headers/query; validated response status and metadata helpers, including common REST statuses and fixed typed errors (FANG-034); owned handler captures and request-scoped typed state (FANG-017). **Planned:** text/HTML/binary and negotiation helpers. |
| Binding and representation | Gin/Echo bind query, forms, and JSON with validation; Chi uses standard or separate codecs; Axum provides typed query/form/JSON extractors. | **Implemented:** fixed-length body framing, query decoding, and bounded JSON text/string helpers. **Not implemented:** form-body binding, object binding, or XML. |
| Middleware and errors | Gin supports ordered middleware, abort, and recovery; Echo supports global/group/route middleware and central error handling; Chi composes `http.Handler`; Axum composes Tower layers and error mapping. | **Implemented:** matched-route pre-handler callbacks, short-circuiting, fallible handlers, and fixed redacted typed-error mappings (FANG-008, FANG-017); global/group/route contextual scopes and configurable error policies (FANG-018). Rattle panics abort and cannot provide unwind-based recovery. |
| Security policies | Gin trusted-proxy configuration and extensions; Echo and Tower HTTP provide CORS, body limits, request IDs, rate limits, and security headers; Chi exposes opt-in middleware. | **Implemented:** strict framing/Host validation, fixed bounds, per-server body limits/timeouts, bounded chunked-body framing, and the opt-in matched-route `X-Content-Type-Options: nosniff` policy (FANG-012, FANG-021, FANG-022). **Implemented; hosted verification pending:** an opt-in router-wide CORS policy (FANG-022). **Not implemented:** trusted proxies, authentication/session policy, rate limiting, or compression. **Planned:** remaining scoped operations policies (FANG-022) and relevant protocol gates (FANG-012, FANG-020). Authentication primitives, sessions, and compression remain separate feasibility decisions. |
| Files, templates, and uploads | Gin/Echo render templates and handle uploads; Chi can mount `net/http.FileServer`; Axum examples use Tower file services and feature-gated multipart extraction. | **Implemented:** bounded attachments from application-owned bytes. **Not implemented:** static files, downloads, or multipart. Rooted filesystem serving remains blocked on a verified confinement and regular-file open contract at the pinned Rattle revision; see [filesystem path safety](docs/STATUS.md#filesystem-path-safety). Template integration remains planned. FANG-025 is separate. |
| Lifecycle, streaming, and upgrades | Gin/Echo/Chi use host server shutdown and streaming facilities; Axum exposes graceful serving, SSE, and feature-gated WebSockets. | **Implemented:** one synchronous exchange per accepted connection, serial serving, and opt-in fixed-worker concurrency with bounded FIFO admission and cooperative queued-work cutoff (FANG-016, FANG-019); no streaming or upgrades. **Planned:** streaming/SSE (FANG-023) and WebSocket/transport feasibility (FANG-026). |
| Testing and performance | All four projects provide wire, router, or service tests; Gin, Echo, Chi, and Axum maintain benchmarks. | **Implemented:** parser, loopback, downstream-consumer, middleware, exact-wire, and executable-example checks on hosted Linux. **Benchmark infrastructure:** comparative loopback measurements are running in hosted CI; verified results will be published only after the optimized-master comparison (FANG-027–031). Do not add hard thresholds until runner variance is measured. |

### Pinned Rattle constraints

The [pinned Rattle guide](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md), [reference](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/REFERENCE.md), and `std` sources establish blocking TCP and socket timeouts, `Read`/`Write`, OS threads, synchronization, filesystem access, and Linux signals. They do not provide an HTTP server, TLS, JSON/XML codec, template engine, or package manager. FFI contracts are axioms and the executable has no theorem covering foreign code; do not treat FFI TLS as verified. Panics abort without unwinding. `Signals::new` must run before the first thread spawn. These are constraints to verify in each feature's hosted acceptance tests, not blanket claims that all corresponding features are impossible.

## Post-MVP milestones

Every implementation task requires proof-enabled checks on GitHub-hosted `ubuntu-24.04`, explicit affected Fang and consumer targets, regression coverage, and documentation of actual limits. Add an executable example when it demonstrates user-visible behavior. Keep the existing read-only toolchain baseline and do not weaken proofs. Tasks are Planned until work starts.

### Permanent formal verification track

Formal properties are an independent cross-cutting workstream, not a synonym for tests, compiler effect checks, or successful proof-enabled builds. Each property names the production behavior it constrains, uses a machine-checked proof under the pinned Rattle toolchain, and is verified on GitHub-hosted Linux at an exact commit SHA. A CI link records the run and attempt, named target, and proof location. Do not call a property verified from tests alone, absence of panics, or an effect check. Do not weaken an upstream specification, disable proof checking, or add an assumption that is not itself established. Keep safety claims separate from liveness claims; blocked user code is not required to terminate.

Use these states for every individual property:

- **Planned:** a precise property and implementation target are recorded, but no proof implementation exists.
- **Implemented:** a proof artifact or checked contract exists for the named production behavior, but the exact-head hosted proof check has not passed.
- **CI-verified:** the proof-enabled named hosted target passed at the recorded exact Fang commit SHA; its run/attempt and proof location are linked.
- **Deferred:** pinned-toolchain evidence identifies why the property cannot currently be expressed or discharged. State the exact limitation and retain independent properties that remain provable.

The acceptance column describes what a proof must establish, not what the tests have established. Status applies to the whole named property unless a narrower increment is listed separately.

Current evidence is narrower than the candidate properties: Fang's root crate opts into the Rust dialect (`src/lib.rt`), whose pinned Rattle guide says its desugaring is checked for safety but has no functional specification. `proofs/Lib.antt` discharges three preconditions for the production listener-poll call; it does not prove HTTP behavior. Existing root and consumer tests establish sampled behavior, not universal functional correctness. FANG-035 is the first production-linked Fang functional contract.

| Area | Production scope | Formal acceptance criteria | Liveness boundary | Complementary tests | Formal status |
| --- | --- | --- | --- | --- | --- |
| HTTP parsing and framing | `src/protocol.rt`; refill and dispatch in `src/lib.rt` | At each input split, consumed bytes are within the available input. On completion, `input = message ++ suffix`: `message` contains exactly one head and its framed body, the consumed count is `len(message)`, and `suffix` is unchanged. Include empty, fixed-length and chunked bodies and a pipelined suffix already in the buffer. | Bound pure parsing by finite input; do not infer socket progress. | Fragmentation, framing and pipelining tests in the root crate and loopback targets. | Broader property planned; buffered fixed-length and one chunk-payload-byte contracts implemented, hosted verification pending |
| Routing | Compiled dispatch in `src/routing.rt` | For each valid compiled table, select the unique best complete method/path match by left-to-right literal, parameter, wildcard precedence. Each winning capture equals `path[start..end]`, with offsets inside the raw path; exclude query bytes. Distinguish an empty wildcard suffix, a method miss and a path miss. | Prove search terminates on finite tables, not that handlers return. | Precedence, conflicts, captures and wire outcomes. | Planned |
| Middleware | Matched-route dispatch in `src/routing.rt` | For a normal result, the trace equals the registered pre-order, handler, then entered posts in reverse. For an early response, stop pre-order at the producing layer, omit the handler and unwind through that layer. Pre/handler error runs no posts; post error discards the draft and runs no further posts. Include an empty chain. | Specify the trace for returning callbacks; a blocked callback need not return. | Consumer order, early-response and draft-discard cases. | Planned |
| Request limits | Size parsing in `src/protocol.rt`, cap configuration in `src/server.rt`, body buffering in `src/lib.rt` | Accepted payload length is at most the configured cap. For in-range sizes, computed lengths and endpoints equal their natural-number values without wrap. For oversized declarations, prove excess classification and continued syntax validation, not exact decoding of the full oversized number. Accept an otherwise valid exact-cap body; reject a valid over-cap declaration or chunk before allocating or consuming the excess as payload. Distinguish malformed size syntax from excess size. | No real-time bound on a stalled peer or delayed system call. | Size boundaries, overflow-shaped declarations, fragmentation and timeouts. | Broader property planned; FANG-035 byte step CI-verified separately |
| JSON subset | `JsonText` and quoting in `src/json.rt` | Parse succeeds exactly for one supported document within bounds, preserving its bytes. For valid UTF-8 `s` whose quoted form fits, `decode(parse(quote(s))) = s`. Check the specified errors for invalid UTF-8, trailing data, unpaired surrogate, non-string root on decode, depth 32/33 and size 65536/65537, including escape expansion on quote. | Bound the scan by input length and nesting limit; exclude application code and allocation failure. | Parser, escape, Unicode, size and depth tests. | Planned |
| Concurrency | Admission, queue and worker transitions in `src/server.rt` | Every transition preserves `active <= workers`, `queued <= capacity` and at most one socket in admission. Each live socket has exactly one owner; enqueue transfers it to the FIFO, dequeue to one worker, and full-queue refusal closes it without dispatch. Include empty and full queues. | No fairness or progress guarantee for blocked workers, callbacks or I/O. | Consumer capacity, overload and worker-lifecycle tests. | Planned |
| Graceful shutdown | Serial stop and concurrent drain/join in `src/server.rt` | Allow at most the one admission already racing with stop; admit none after the drain transition. In concurrent drain, close the listener before further queue transitions. Under the queue lock, authorize dequeue only when its sampled monotonic time is before the cutoff; do not claim the pop or dispatch completes before the cutoff. Zero drain permits no dequeue. Discard leftovers without dispatch; return only after started workers join. | Completion requires workers to be scheduled, callbacks and I/O to return, and the monotonic clock to progress. The cutoff is not a return deadline. | Consumer idle/active stop, drain, listener release and rebind cases. | Planned |

#### First proof increment

- [ ] **FANG-035: Verify bounded request size steps** — In progress; Content-Length byte step CI-verified, merge pending
  - **Objective:** Start the formal track with a small safety property tied directly to production request parsing.
  - **Scope:** The header loop in `src/protocol.rt` calls `content_length::step` in `src/content_length.rt`. Its total contract has no `requires`: a byte outside ASCII `0`–`9` returns `None` for any accumulator `n`; a digit returns `Some(10 * n + digit)` when `n <= 65536`, and `Some(n)` otherwise. The largest computed update is 655369. The proof tactic in `proofs/Lib.antt` targets this helper only. The contract does not cover the header fold, body size enforcement, or parser framing.
  - **Dependencies:** FANG-012, FANG-015, pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`.
  - **Acceptance:** The proof refers to the production helper called by the parser, states an exact unconditional result contract for every `usize` and byte, and introduces no unchecked assumptions or axioms. The valid-digit update is shown to be overflow-safe from the branch condition; nondigits are rejected even after an oversized prefix. Keep existing parser tests as complementary evidence; they do not prove the byte-step contract or the complete fold. A proof-enabled GitHub-hosted Linux job builds `//:fang` and runs the linked protocol and exchange verdict targets at the exact Fang SHA. Record the proof path, target, run/attempt, and SHA here. If pinned Rattle cannot express the property, document the exact blocker and proceed with independent properties.
  - **CI-verified property:** Contract in `src/content_length.rt`; proof tactic in `proofs/Lib.antt`. At Fang SHA `d41b10fa2e049ce59b772afc75261f0c424026b6`, GitHub-hosted run [50696380441, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50696380441) passed the proof-enabled `//:fang` build and `//:protocol_test //tests:exchange_loopback_test` (job [156435054092](https://github.com/hvckfy/Rattle-Fang/actions/runs/50696380441/job/156435054092)). The linked consumer verification also passed in job [156435054106](https://github.com/hvckfy/Rattle-Fang/actions/runs/50696380441/job/156435054106). The proof does not cover the full header fold or request framing.

  - **Chunk-size step:** `chunk_size` in `src/protocol.rt` calls `chunk_size::step` after `hex` accepts a byte. For every `usize` accumulator `n`, `u8` digit `d`, and `usize` budget `left`, its total contract returns `Some(16*n+d)` exactly when `d <= 15` and the natural-number sum is at most `left`; otherwise it returns `None`. Equivalently, a valid nibble fits exactly when `d <= left` and `n <= (left-d)/16`. Arithmetic widens before the update and narrows only within budget. The parser still checks syntax after excess. Full chunk decoding, extension grammar, buffer append bounds, HTTP framing, and socket progress remain outside the proof.
  - **Chunk-size acceptance:** Check `src/chunk_size.rt` with the function-specific tactic in `proofs/Lib.antt` on GitHub-hosted `ubuntu-24.04`: proof-enabled `//:fang`, `//:protocol_test`, `//tests:exchange_loopback_test`, and linked consumer checks at the exact PR head. The Content-Length run is not evidence for the chunk-size step.
  - **Buffered fixed-length transfer (implemented):** `read_request` calls `copy_buffered` in `src/buffered_body.rt`. Its unconditional contract rejects `next > end` or `end > bytes.len()` without changing the cursor or destination. Otherwise it copies `k = min(end - next, dst.len())` bytes, leaves the rest of the destination intact, and advances the cursor by `k`. The old input window equals the copied prefix followed by the shared input from the new cursor to `end`. The invalid-window branch is defensive and unreachable in the current production loop by inspection; it is not a proved `Input` invariant. This covers one buffered transfer, not the head, refill, socket progress, chunked framing, or next-request parsing. Acceptance requires the same exact-head hosted targets as the chunk-size step.
  - **Chunk payload byte:** `Chunks::push` calls `consume` in `src/protocol/chunk_data.rt` for `Data(left)`. On normal return, zero yields `None` and leaves the body unchanged; a positive count yields `Some(left - 1)` and appends exactly the input byte after the old body. The caller treats `None` as malformed and `Some(0)` as the transition to `DataCr`. No positivity precondition is needed. A vector push may allocate and abort on heap exhaustion; the contract does not guarantee return. This step is independent of chunk-size digits and does not establish limits, extension syntax, framing, buffer consumption, suffix preservation, or socket progress.
  - **Planned framing successor:** Specify the `DataCr`/`DataLf` delimiter transitions after the last payload byte, including rejection of an unexpected byte without appending it.

### Phase 6: Request and application foundations

- [x] **FANG-012: Read bounded Content-Length request bodies** — Complete; hosted checks passed
  - **Objective:** Let handlers inspect bounded request payloads without weakening framing or deadlines.
  - **Scope:** Accept one decimal `Content-Length` within a documented limit; read exactly that many bytes under the existing monotonic read budget; expose owned body bytes. Reject duplicates, lists, invalid lengths, `Transfer-Encoding`, `Expect`, and `Upgrade`; preserve close-after-one semantics.
  - **Dependencies:** FANG-009.
  - **Acceptance:** Hosted protocol and consumer tests cover absent/zero length, exact limit, over-limit, duplicate and malformed lengths, fragmented reads, premature EOF, bytes after the declared body, and deadline behavior. Fixed errors never reflect input.

- [x] **FANG-013: Add request metadata and response helpers** — Complete; hosted checks passed
  - **Objective:** Provide safe access to common headers/query data and practical response metadata.
  - **Scope:** Preserve repeated request headers in wire order and provide case-insensitive lookup, raw query access, and on-demand byte-oriented query decoding capped at 32 pairs. Add validated response metadata capped at 32 lines and 8 KiB, restricted content type, local 302 redirects, cookies with fixed security attributes, and explicit 400/204 statuses. Reserve all framing fields and reject injection.
  - **Dependencies:** FANG-012.
  - **Acceptance:** Proof-enabled hosted protocol and consumer tests verify repeated/missing/empty headers, query parsing and malformed/control/limit boundaries, atomic metadata limits, header injection, reserved fields, cookie octets and duplicate names, redirect traversal/open-redirect rejection, and exact 1.0/1.1 GET/HEAD/204/302/error framing. Fixed 400/413/404/500 responses remain independent of application metadata. An executable consumer example exercises query-driven responses; docs state byte, count, API compatibility, and TLS limitations.

- [x] **FANG-014: Add dynamic routes, groups, and dispatch tests** — Complete; hosted checks passed
  - **Objective:** Support useful REST route structures with predictable behavior.
  - **Scope:** Named path parameters, wildcard routes, nested groups, group middleware composition, duplicate/conflict detection, deterministic precedence, method-not-allowed, and an `Allow` header. Keep the existing exact-route behavior compatible.
  - **Dependencies:** FANG-013.
  - **Acceptance:** Unit and external-consumer tests cover route precedence, prefix boundaries, malformed/duplicate captures, group order, conflicts, 404/405, and unchanged exact matching. Keep wire tests for observable status and headers.

- [x] **FANG-015: Add bounded JSON handling** — Complete; hosted checks passed
  - **Objective:** Support common JSON APIs with explicit size and failure behavior.
  - **Scope:** Dependency-free [JSON validation and string helpers](docs/DESIGN.md#bounded-json-implemented-hosted-verification-passed) for UTF-8 documents up to 65,536 bytes and 32 container levels. Borrow validated request text, validate owned responses, and quote or decode string roots. No reflection or object binding. XML remains excluded: the pinned library has no XML codec and no compatible maintained alternative or consumer requirement has been established.
  - **Dependencies:** FANG-012, FANG-013.
  - **Acceptance:** Hosted consumer tests execute valid and malformed JSON requests, wrong content types, boundary sizes, serialization round trips, and redacted errors. Any dependency requires a pinned-source/toolchain/license review before adoption.

- [x] **FANG-016: Run a configurable standalone server** — Complete; hosted checks passed
  - **Objective:** Let an independent Rattle application accept requests continuously.
  - **Scope:** Own and bind an explicit address before serving; report the actual bound address and listener errors. Run a serial accept-and-dispatch loop with configurable request/response body caps (1–65,536 bytes), idle, total-read, and total-write timeouts (each positive and at most 24 hours), and a cooperative one-way stop flag. Keep the existing one-shot APIs/defaults. Stop while idle by polling a nonblocking listener; a stop racing with admission may permit one exchange. A stop cannot interrupt synchronous middleware/handler code, and no drain or hard stop deadline is promised. No concurrency claim.
  - **Dependencies:** FANG-012, FANG-013.
  - **Acceptance:** Proof-enabled downstream hosted tests bind an ephemeral loopback port, handle multiple distinct clients through one server instance, verify exact responses and close-after-one behavior, lower request/response cap behavior and invalid configs, occupied-port/startup errors, timeout lower/upper validation boundaries, idle and total read/write budget arithmetic, a trickled incomplete request that remains below idle intervals but exceeds the total-read budget, idle client timeout followed by a successful next request, idle stop without a wake-up client, and stop after an admitted controlled callback returns. Keep time budgets monotonic and separate; progress never restarts total read/write budgets. Do not claim kernel write-timeout coverage without controlled backpressure. Record cooperative stop/handler limitations; check all socket assumptions on the pinned runner.

### Phase 7: Application state and server lifecycle

- [x] **FANG-017: Add request-scoped state and application errors** — Complete; hosted checks passed
  - **Objective:** Allow handlers to share explicit state and carry structured internal errors without leaking them.
  - **Scope:** Design owned/captured handler state and request-scoped values using proven Rattle closure, lifetime, and synchronization contracts; map typed errors to safe responses. Avoid globals and preserve the simple route constructor where possible.
  - **Dependencies:** FANG-014, FANG-016.
  - **Acceptance:** Separate consumer tests prove state ownership, per-request isolation, handler/error mapping, panic limitations, and no diagnostic or request-data disclosure. The proof-enabled [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50589414227/job/156099813045), [exchange job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50589414227/job/156099813401), [Rattle prerequisite job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50589414229/job/156099812916), [docs job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50589414253/job/156099812949), and [archive reproduction job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50589414242/job/156099946392) passed on PR #17 at `1f825b0704524f7a615e3a11d534bef261318882`, merged as `4081bf20209402b476d67a5066fde29120dcb07a`.

- [x] **FANG-018: Scope middleware and configurable error handling** — Complete; hosted checks passed
  - **Objective:** Support reusable policies at application, group, and route scope.
  - **Scope:** Add matched-route-only global, group, and route contextual layers to the compiled router. Run pre-handlers from broad to narrow scope and post-handlers in reverse for successful or early responses; skip posts after pre/handler errors and discard a response when a post fails. Configure independent not-found, method-not-allowed, and callback-error policies while preserving default fixed responses, status, sorted `Allow`, response caps, and redaction fallbacks. Keep exact-route APIs unchanged. Do not promise panic recovery.
  - **Dependencies:** FANG-014, FANG-017.
  - **Acceptance:** Hosted proof-enabled tests exercise global/group/route ordering, short-circuit and reverse finalization, callback failures, fresh request state, default/custom 404 and 405, typed/legacy error mapping, exact HTTP/1.0 and 1.1 GET/HEAD framing, unchanged `Allow`, parser bypass, cap fallback, and redaction. The [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50594423753/job/156115175288), [exchange job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50594423753/job/156115175465), [Rattle prerequisite job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50594423715/job/156115175044), [docs job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50594423666/job/156115174902), and [archive reproduction job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50594423697/job/156115214720) passed on PR #19 at `25274a06e602e5bd4dd69ad161912c4b29fa99d0`, merged as `510da0319edbba448a4c500d5928768ed0acacde`.

- [x] **FANG-019: Add bounded concurrent serving and shutdown** — Complete; hosted checks passed
  - **Objective:** Handle independent connections concurrently and stop without leaking resources.
  - **Scope:** Verified thread ownership, bounded workers/queue, overload behavior, listener wake/stop, signal registration order, connection cleanup, and a documented drain deadline. Do not claim interruption of synchronous user handlers unless verified.
  - **Dependencies:** FANG-016, FANG-017.
  - **Acceptance:** Hosted proof-enabled loopback tests exercise parallel handlers, worker/queue capacity, overload closure, queue time against read budget, idle and active stop, queued drain/discard, fatal accept wakeup, listener release ordering, and repeated rebind. The [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50601760187/job/156138094890), [exchange job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50601760187/job/156138094620), [Rattle prerequisite job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50601760235/job/156138094723), [docs job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50601760216/job/156138094917), [package job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50601760171/job/156138094547), and [archive reproduction job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50601760171/job/156138149417) passed on PR #21 at `0b40d82c743ff0781d915ed112a3f9ed71137704`, merged as `3981454c4c6617bb8b2dfba47e97b7967791c9de`. A hosted mutation check also confirmed both listener-release probes fail when their corresponding ordering is reverted.

### Phase 8: HTTP/1.1 and response delivery

- [x] **FANG-020: Support persistent HTTP/1 connections** — Complete
  - **Objective:** Reuse connections safely after request framing is complete.
  - **Scope:** HTTP/1.0/1.1 keep-alive semantics, per-request deadlines, bounded requests per connection, idle timeout, and no ambiguous pipelining unless explicitly supported.
  - **Dependencies:** FANG-012, FANG-016, FANG-019.
  - **Acceptance:** Two-or-more sequential requests on one socket produce exact separate responses; client close, idle expiry, malformed second request, request cap, and handler errors close predictably. Prove no body or pipelined bytes are misframed.
  - **Verification:** [PR #23 checks](https://github.com/hvckfy/Rattle-Fang/pull/23/checks) passed at `22d6e2d6477b5331168b92c9d0c5d6d117db5e31`; merged as `78786a87a20095ba1fb1859804b92f9be782e9c1`.

- [x] **FANG-021: Decode bounded chunked request bodies** — Complete; hosted checks passed
  - **Objective:** Support valid HTTP/1.1 chunked bodies without request-smuggling ambiguity.
  - **Scope:** All routed HTTP/1.1 exchanges accept only one exact chunked transfer coding. Validate and ignore extensions, reject trailers and declarations, preserve raw header metadata, and keep close-after-one and persistence policies separate from decoding.
  - **Dependencies:** FANG-012, FANG-020.
  - **Acceptance:** Enforce `request_body_limit` on decoded bytes (default and maximum 65,536); cap each chunk-size line at 1,024 bytes including CRLF and all non-payload chunk framing at 65,536 bytes including the final CRLF. Hosted root, consumer and archive checks exercise exact/over limits, every input split, binary payloads, strict delimiters and extensions, premature EOF, absolute/idle budgets, cancellation, terminal 400/413/501 errors, CL/TE ambiguity, and exact in-order next-message boundaries.
  - **Verification:** Root, consumer, docs, package, Rattle prerequisite, and extracted-archive checks passed on PR #29 at `3052ce3dfa7eae6c5d2015ef2bf670d2ff4898b0`; merged as `6ab9f3c83c16c5710303172bb963fabdcf5ca9c2`.

- [ ] **FANG-022: Add security and operations middleware** — In progress
  - **Current slice:** Opt-in `X-Content-Type-Options: nosniff` for matched normal and early responses. Exact-head hosted consumer and extracted-archive checks passed on PR #42 at `c6918b9802fe4f5193d10d894d33ff37671c8401`. An opt-in router-wide CORS policy with preflight handling is implemented; its hosted checks are pending. Other policies remain planned.
  - **Objective:** Provide composable opt-in controls for common deployments.
  - **Scope:** Request IDs, structured logging boundary, security response headers, CORS, rate limiting, request-size/timeout policy, and explicit trusted-proxy configuration. Authentication remains application-provided unless a concrete safe primitive is justified.
  - **Dependencies:** FANG-013, FANG-018, FANG-019.
  - **Acceptance:** Each included policy has default/allow/deny/boundary tests and an executable consumer example; proxy metadata is ignored unless explicitly trusted.

- [ ] **FANG-023: Add bounded streaming responses and SSE** — Planned
  - **Objective:** Deliver incremental response data with explicit backpressure and disconnect behavior.
  - **Scope:** Streaming writer contract, flush semantics, disconnect/error handling, bounded buffering, and SSE framing; keep compression separate.
  - **Dependencies:** FANG-019, FANG-020.
  - **Acceptance:** Hosted loopback tests verify partial delivery, exact framing, slow client, disconnect, memory bounds, and shutdown interaction; one independent consumer example runs.

### Phase 9: Files and protocol integrations

- [ ] **FANG-024: Serve static files and templates safely** — In progress; filesystem-backed serving is blocked on a verified rooted regular-file open contract
  - **Objective:** Support common content delivery without path traversal or unsafe rendering.
  - **Current slice:** Bounded in-memory attachment responses with an application-chosen ASCII filename. The [consumer fixture](tests/consumer/attachment_example.rt) serves fixed bytes on literal GET and HEAD routes.
  - **Planned:** Rooted static files, MIME/conditional response behavior as supported, and template integration only with contextual escaping and pinned source.
  - **Dependencies:** FANG-013, FANG-016.
  - **Acceptance:** Hosted tests cover traversal/encoded paths, symlink and root policy, missing files, response limits, and HTML escaping. Do not expose arbitrary filesystem paths.
  - **Current blocker:** This applies to filesystem-backed serving. HTML-text escaping is an independent slice; it does not establish file confinement or complete FANG-024.
  - **Verification:** At pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, path-based `File::open` and `OpenOptions::open` do not establish root confinement; `canonicalize` is a separate pathname check and does not bind a later open to the checked object. The `openat2` wrapper contract does not establish path-resolution containment or that a readable open avoids special files. Descriptor metadata arrives after open. See [the filesystem safety assessment](docs/STATUS.md#filesystem-path-safety). Reopen only when the pinned contract or a verified wrapper provides root-relative confinement and a safe regular-file acquisition path.

- [ ] **FANG-025: Support bounded form and multipart uploads** — Planned
  - **Objective:** Handle URL-encoded and multipart input without unbounded buffering.
  - **Scope:** Form helpers, field/file count and size caps, streaming to explicitly rooted destinations, cleanup on parse/write failure.
  - **Dependencies:** FANG-012, FANG-013, FANG-016.
  - **Acceptance:** Consumer tests cover valid and malformed boundaries, oversized fields/files, duplicate fields, traversal filenames, interrupted writes, and cleanup.

- [x] **FANG-026: Evaluate TLS, HTTP/2, and WebSocket integrations** — Done; native integrations deferred
  - **Objective:** Determine whether secure and upgraded transports can be supported without unsupported guarantees.
  - **Scope:** Inspect maintained implementations against pinned Rattle/ABI, ownership, platform, dependency and proof constraints. Do not write cryptography or use unverified FFI as a security claim.
  - **Dependencies:** FANG-016, FANG-019.
  - **Acceptance:** Either an independently reviewed, hosted interoperability prototype meets documented security/proof criteria, or the exact upstream limitation and reason to defer each protocol are recorded. HTTP/2 and WebSockets are not claimed without successful end-to-end checks.
  - **Verification:** At pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, `std` provides no native TLS, HTTP/2, or WebSocket implementation. TLS would introduce foreign-code trust for handshake, identity, key, and transport behavior without a whole-executable theorem. HTTP/2 additionally needs connection/stream ownership, flow control, header limits, and cancellation that Fang's complete-request HTTP/1 exchange does not provide. WebSocket upgrade is rejected and the exchange has no socket-and-buffer handoff. The exact limitations and conditions for reopening each evaluation are recorded in [Status](docs/STATUS.md#transport-integration-evaluation). No candidate dependency or interoperability prototype was approved or tested.

### Phase 10: Developer experience

- [x] **FANG-028: Add a high-level App API** — Complete
  - **Objective:** Make a minimal Fang application straightforward to register and start without hiding the verified low-level APIs.
  - **Scope:** Add an owning `App` setup facade with common HTTP method registration, custom-method registration, existing `RouteGroup` composition, ordered router middleware, bounded text/no-content response helpers, a safe loopback startup default and explicit-address startup. Delegate dispatch, framing, middleware/error policy, connection reuse and limits to the existing compiled router and server; expose `into_router` for advanced server configuration. Preserve existing `serve_one*`, `RouterBuilder`, and `Server` APIs. Keep a realistic minimal example within 10–15 lines of idiomatic Rattle; no parallel context, router, server, or response-framing implementation.
  - **Dependencies:** FANG-014, FANG-016, FANG-017, FANG-018, FANG-020.
  - **Verification:** [PR #26 checks](https://github.com/hvckfy/Rattle-Fang/pull/26/checks) passed at `7aa41718b8cbe25b0242e67def2ac926b392ea5a`; merged as `3f5f7bc6ca688bf469625efa4cb894660a368fc9`.
  - **Acceptance:** A proof-enabled downstream target compiles and runs the exact documented minimal example; a separate loopback consumer test covers method helpers/custom methods, nested groups, middleware order and early/error behavior, state isolation, misses/parser bypass, response helpers/limits, HEAD and 204 framing, and normal startup failures. Preserve close-after-one low-level APIs. Run named root, consumer, docs, package, and extracted-archive checks on the pinned hosted Linux toolchain. Update README and getting-started/design/status documentation only with behavior verified by those checks.

### Phase 11: Core performance engineering and network runtime

Measure the public runtime before changing it. Keep benchmark correctness checks separate from noisy shared-runner performance observations. Include changes to accept, admission, workers, and request/response memory use in this core sequence rather than treating performance as an optional extension.

- [x] **FANG-027: Establish a reproducible Fang vs. Gin baseline** — Complete
  - **Objective:** Measure observable HTTP behavior and end-to-end costs using the actual public application and server APIs.
  - **Scope:** Pinned, optimized proof-enabled Fang and release-mode Gin, one loopback runner, identical plaintext and static JSON responses, the same client, HTTP/1.1 keep-alive and new TCP at 1 and 16 concurrent clients. Warm up each fresh process, then measure each scenario at least twice per framework in alternating order. Record throughput, average and P50/P95/P99 latency, successes/errors, server CPU, peak RSS, and executable size; unavailable metrics carry a reason.
  - **Dependencies:** FANG-019, FANG-020, FANG-028.
  - **Acceptance:** The [dedicated GitHub-hosted workflow](.github/workflows/benchmarks.yml) builds `//:fang_server` and the Go fixtures once; the request-generator tests and routine workload pass exact response and count checks in both orders. Verify suite execution against the exact PR head and applicable `master` pushes; docs-only changes do not ordinarily start the suite. Review pins, server configuration, connection reuse, raw logs, structured JSON, summary, artifact retention, and repro instructions. Do not gate on performance thresholds. Docs CI passes; [publish only verified results](docs/benchmarks.md#latest-verified-results).
  - **Verification:** Routine benchmark and correctness passed on PR #31 at `ba9b7f1e8d0d3e2de440fc11611ef66940455f82`. The post-merge `master` routine matrix passed at `6cfd1966e0ea8b962b177dda29c8ef8bee654af5` in [run 50644533668, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50644533668); the verified values and limitations are recorded in [the benchmark report](docs/benchmarks.md#latest-verified-results).

- [x] **FANG-029: Verify extended scaling and publish traceable comparisons** — Complete
  - **Objective:** Track concurrency scaling and make each comparison traceable to its hosted measurements.
  - **Scope:** Manual extension to 64, 256, and 1024 clients in both connection modes. Distinguish serving fixed JSON bytes from object serialization or binding; compare the latter only if matching functionality becomes available. Report repeated measurements, relative deltas, and runner variance without automatic performance gates or automatic commits.
  - **Dependencies:** FANG-027; equivalent serializers only for any future object serialization case.
  - **Acceptance:** Dispatch the extended matrix on GitHub-hosted `ubuntu-24.04`, verify correctness, repeated alternating order, artifacts and summary, and document exact tested commits, toolchain, server config, both payloads and connection modes, and relative deltas. Update the committed results snapshot from verified artifacts only and link its exact run and attempt. Record any unsupported case with evidence rather than omitting it silently.
  - **Verification:** The extended matrix passed all cases with two samples per framework at `6cfd1966e0ea8b962b177dda29c8ef8bee654af5` in [run 50644825269, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50644825269). The [report](docs/benchmarks.md#latest-verified-results) records per-case medians, CPU/RSS ranges, binary sizes, the non-equivalent serializer case, and the observed variance. A second extended diagnostic run at current `master` `021d9e65c01b23b82e0d33039f06f2e167510520` passed in [run 50647136389, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50647136389); it is kept separate because it used a different revision and runner.

- [ ] **FANG-030: Profile runtime bottlenecks before optimization** — In progress
  - **Objective:** Determine whether listener waiting, admission/worker scheduling, parsing, middleware/dispatch, response construction, or allocation dominates measured cases.
  - **Scope:** First reproduce with matched 64-, 256- and 1,024-client controls across both payloads and connection modes, fresh processes, counterbalanced order, and separate warm-up records. Split synchronized batch release, dial, first-byte, body-validation, socket-close and worker-completion times; collect individual tail counts and both client/server CPU with their measurement windows. Compare 4,096 and 16,384 requests and synchronized versus staggered starts to distinguish batch startup effects from a sustained limit. Correlate pre-accept delays with TCP listen/retransmission counters; only add bounded queue-lock, accept/enqueue/dequeue and worker-occupancy instrumentation if phase timing localizes delay after accept. Compare diagnostic-on/off overhead. Check profiler permissions, sampling overhead, and attribution on the pinned compiler first. The pinned [Rattle guide](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md#what-is-missing) describes function names but no line or unwind tables; inlined code is attributed to the caller. If stack/line attribution or runner counters are unavailable, record why and use bounded instrumentation or targeted benchmarks as separately labeled evidence.
  - **Dependencies:** FANG-027; FANG-029 for claims about extended concurrency.
  - **Acceptance:** Publish reproducible profiles or targeted measurements with exact revisions, named hosted commands, overhead/attribution limits, repeated baseline samples, and the evidence for the next change. Identify whether the delay is pre-accept, accept-to-response, or post-response/worker release, and show that the candidate phase accounts for wall time in slow samples but not matched fast controls. Do not propose a production optimization from a ~4k batch result or P99 alone. Separate measured bottlenecks from hypotheses and preserve proof-enabled tests.
  - **Initial measurement lead:** The first extended run at `6cfd196` had both Fang plaintext/new-TCP/256-client samples near 3.7–3.9k req/s versus Gin's 38–39k, with Fang P99 values 9.40 ms and 1,047.78 ms; all requests succeeded. The follow-up at `021d9e6` again had one such low 256-client sample (3,846.66 req/s) and one at 36,223.41 req/s. It also had low samples roughly 3.65–4.1k req/s in JSON keep-alive/256, JSON keep-alive/1,024, and both JSON new-TCP/1,024 repetitions; each measured sample still had 4,096 successes and zero errors. These are short 4,096-request batch outcomes, not evidence of a sustained ~4k req/s ceiling: the client wall-clock timer includes gate release, dials, response validation, socket close, and completion of the slowest worker, while per-request timing starts separately and excludes each final socket close. P99 may miss a small number of batch outliers, and server CPU is measured over a different process window. Runner and revision differed, and these are observations rather than proof of a shared cause. First reproduce with matched controls and split phase timings; profile listener/admission/worker and TCP/connection-close paths only where the delay is localized.
  - **Follow-up diagnostic evidence:** Manual hosted run [50655211587](https://github.com/hvckfy/Rattle-Fang/actions/runs/50655211587) on Fang commit `8663f8c1112f6605010d96d88e7a543448bd4b4d` found that all 67 and 42 one-second tails in two traced 1,024-client samples spent at least one second in TCP dial; their exchange-start-to-first-byte maxima were 4.03 ms and 3.92 ms. Shared network-namespace deltas for listen overflows, listen drops, and SYN retransmissions were 67/67/67 and 42/42/42. The evidence supports connection-establishment delay associated with listener pressure and retransmissions in these samples, but does not identify a listener or prove cause; untraced samples do not provide per-request attribution. Pinned Rattle requests backlog 128, distinct from Fang's 1,024-entry application queue. The run did not record `somaxconn` or effective listener queue limits. Measure these and accept/admission/handoff phases in a follow-up hosted experiment before considering a serving change. See [the diagnostic report](benchmarks/diagnostics.md#initial-connection-tail-observation).

- [ ] **FANG-031: Evaluate responsive network scheduling and apply measured improvements** — In progress
  - **Implemented in unmerged task-branch commit `e3d06e6`; hosted verification and two same-head diagnostic runs passed:** Configure the Linux listen backlog after bind without a fork, using the official compiler and the default request of 128. At exact head `0a0e71d7919f8438f442dbc16a4bc7aa875cfa79`, PR #49's proof-enabled build, exchange, consumer, benchmark, package, docs, and extracted-archive reproduction checks passed. The unchanged Rattle-baseline workflow was skipped by the path classifier. The first [same-runner backlog comparison](benchmarks/diagnostics.md#first-hosted-comparison) passed all 16 process records in [run 50701561021, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50701561021); the independent same-head replication passed all 16 records in [run 50703336477, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50703336477). Both show workload-specific connection-establishment tails in the 128-backlog arm that were absent in the 4096 arm, but the second run also shows large between-repetition variability. This remains finite experimental evidence, not proof of universal causality, a stable throughput gain, or a capacity limit. Do not select a larger default. Migrate to a supported initial backlog parameter only after an official pin offers it and parity and proof-enabled checks pass.
  - **Objective:** Improve latency and resource use where FANG-030 demonstrates a bottleneck without weakening proofs or changing existing server defaults or behavior. This work adds the public additive `ServerConfig.listen_backlog` field with default 128 and validated range `1..=2147483647`: callers using `..ServerConfig::default()` remain source-compatible, while callers with exhaustive `ServerConfig` struct literals must add the new field or use `..ServerConfig::default()`.
  - **Scope:** The initial bounded optimization uses the pinned Linux `poll` wrapper only as a scheduling hint for serial and concurrent nonblocking accept. Preserve bounded idle-stop observation, listener ownership, queue transitions, and existing public behavior; the only public API addition is `ServerConfig.listen_backlog` as stated in the objective. Continue evaluating alternatives to the fixed blocking worker pool, including blocking accept on a dedicated thread, supported wake methods, native async scheduling, and readiness-based connection scheduling. Evaluate worker/admission queue design, socket setup, system calls, and buffer reuse separately. The pinned Linux `std` exposes raw [poll](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/os/linux.rt#L5499-L5514), [epoll](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/os/linux.rt#L2020-L2237), and wake primitives including `pipe2`, `eventfd`, `socketpair`, and `signalfd4`. Examine `#[partial] #[unconfined]` and `specs.linux.Made` raw-buffer contracts: do not infer a ready-event relation. Determine whether a safe wrapper/spec can establish the needed behavior under existing contracts, or document the precise missing guarantee. Event-driven serving is a candidate, not predetermined, and blocking threads must not be presented as asynchronous I/O.
  - **Dependencies:** FANG-019, FANG-020, FANG-027, FANG-030.
  - **Verification:** PR #30 passed proof-enabled Rattle prerequisite, exchange, consumer, docs, package, and extracted-archive checks at `0621f30298e994224ed5868bbd929b00634ca795`; merged as `a330eaaadd4aba044186b18cb98c0e3c1c855797`. PR #31 passed those checks plus the routine benchmark at `ba9b7f1e8d0d3e2de440fc11611ef66940455f82`; merged as `6cfd1966e0ea8b962b177dda29c8ef8bee654af5`. The pre-poll run used an Intel Xeon 8573C, PR #31's run used an AMD EPYC 7763, and the post-merge routine run used an AMD EPYC 9V45. These separate-run results do not establish a controlled pre/post-poll speedup.
  - **Acceptance:** Proof-enabled hosted tests cover timeout, interrupted and spurious wakes, invalid descriptors, fatal errors, and stop; existing loopback and shutdown-ordering checks pass. Compare before/after under the same hosted workload and toolchain, then record feasibility evidence and the selected bounded changes or reasons to defer. For further changes, run named proof-enabled protocol, downstream consumer, lifecycle, and benchmark checks for routing/framing equivalence, idle/active stop, queue/drain and overload behavior, timeouts, and resource bounds. Do not introduce unverified FFI or disable proofs to obtain a result.

- [x] **FANG-032: Publish the official Fang documentation website** — Done
  - **Objective:** Give Rattle developers a coherent, searchable guide to Fang's verified capabilities, limitations, and roadmap.
  - **Scope:** Build a static Astro/Starlight site in this repository and publish it on GitHub Pages. Use the existing README, plan, contributor guide, and `docs/` Markdown as the only maintained documentation source; stage or render these sources for the site at build time instead of keeping duplicate Markdown. Provide a distinct Fang identity, responsive navigation, full-text search, light/dark theme support, syntax-highlighted copyable code, and direct navigation for getting started and checkout-based installation, routing, middleware, request/response behavior, server configuration, unstable API details, examples, benchmarks/status, and contributing. Link only to implemented behavior and verified measurements; label experimental/planned work and unsupported benchmark cases accurately.
  - **Dependencies:** FANG-001, FANG-009, and the canonical documentation pages being presented. The site uses pinned Astro and Starlight packages only; it does not depend on the Rattle compiler, a registry service, analytics, a database, paid hosting, or personal infrastructure.
  - **Acceptance:** A clean GitHub-hosted `ubuntu-24.04` build produces the static site and checks all expected routes, links, base-prefixed assets, source references, and rendered anchors. Relevant pull requests validate the site without deployment. A least-privilege GitHub Actions workflow deploys only successful `master` builds to GitHub Pages. Review confirms generated site content is not committed as a second documentation source, dependencies and actions are pinned, no unsupported features/results are presented, and light/dark, responsive layout, search, syntax highlighting, and copy controls use Starlight's built-in capabilities. After merge, verify the live Pages URL and a deep link, add the URL to this README and the repository homepage setting, and record those deployment checks before marking Done.
  - **Verification:** PR #35 (`d472fd9b5a166315bd1e4b7f6d7b198e9b5fa150`) passed the hosted site build and docs checks; PR #37 corrected the home-page smoke label and passed hosted build/docs checks. Post-merge workflow run [50666444143](https://github.com/hvckfy/Rattle-Fang/actions/runs/50666444143) passed deployment and live route, deep-link anchor, example, benchmark, Pagefind, and favicon checks at master commit `a25b8f80c4c2356c0965327a67da5ed0f980cf2f`. The README links to `https://hvckfy.github.io/Rattle-Fang/`, and the repository homepage setting matches that URL.

- [x] **FANG-033: Expose configurable concurrent serving through App** — Done
  - **Objective:** Let concise applications select the verified bounded concurrent server without leaving the high-level `App` API.
  - **Scope:** Add explicit-address concurrent startup with a caller-owned stop flag and `ConcurrentConfig`, delegating to the existing `Server::run_concurrent`. Use the serial App's socket defaults and keep-alive cap. Preserve the simple 10–15 line serial application, existing `App::run` and `run_on(address)` behavior, `into_router`, and low-level server APIs. Do not duplicate routing, worker scheduling, or lifecycle logic in App.
  - **Dependencies:** FANG-019, FANG-020, FANG-028.
  - **Acceptance:** The proof-enabled `//:app_loopback_test` consumer target checks the same registered routes and middleware through serial and concurrent startup, overlapping persistent connections, configuration boundaries, and startup failures. The existing `//:standalone_server_test` continues to verify bounded worker/queue behavior, stop, and drain. Build and run the concise serial and concurrent consumer examples, `//:app_example` and `//:app_concurrent_example`, on the pinned hosted Linux toolchain. Document exact API compatibility and limitations; do not describe the fixed worker pool as asynchronous I/O. Run the named root, consumer, documentation, package, and extracted-archive checks on hosted Linux.
  - **Verification:** All six exact-head checks passed on PR #36 at `e5fc102cb6a78c2519fb7433017186a5fa736603`: [Fang benchmarks](https://github.com/hvckfy/Rattle-Fang/actions/runs/50667241933), [Rattle baseline](https://github.com/hvckfy/Rattle-Fang/actions/runs/50667241936), [documentation](https://github.com/hvckfy/Rattle-Fang/actions/runs/50667241943), [source package and archive reproduction](https://github.com/hvckfy/Rattle-Fang/actions/runs/50667241956), [documentation website](https://github.com/hvckfy/Rattle-Fang/actions/runs/50667241965), and [exchange and consumer](https://github.com/hvckfy/Rattle-Fang/actions/runs/50667241983). The change merged as [205f01b379ef07ea022530d613de5f5785af537b](https://github.com/hvckfy/Rattle-Fang/commit/205f01b379ef07ea022530d613de5f5785af537b).

- [ ] **FANG-034: Improve supported request and REST development ergonomics** — In progress
  - **In-process testing slice:** The unstable `testing::exchange` API feeds one raw HTTP/1 request through a compiled router and returns response wire bytes without a listener. Exact-head hosted checks passed on PR #64 at `7abcf07e06086244639de914a940284cddfb4783`.
  - **Common REST status and typed-error slice:** Adds `Status` values 201, 202, 401, 403, 409, 422, 429, and 503, plus fixed redacted `ApplicationError` classes for 403, 409, 422, 429, and 503. Root protocol tests and the App consumer regression cover exact wire bytes. Exact-head hosted checks passed on PR #65 at the master-synced head `bf307c70b19db8e9fed59020fed47a64fe6c1565`, including proof-enabled root and consumer tests and extracted-archive reproduction; merged as `658efc4ff8eb1231f69b3b1c72bb333a26aa7159`.
  - **Objective:** Make realistic, validated REST handlers easier to build and test using capabilities the pinned Rattle toolchain actually supports.
  - **JSON field access slice:** [Unique root-object field access](docs/DESIGN.md#json-object-field-access-hosted-verification-passed) borrows a value for explicit handler validation. The routing consumer requires one nonempty string and returns a fixed 400 on invalid input. At exact Fang head `b25a5ad0f4aa343fb2d94e0c0ba73012f8f00d5e`, proof-enabled exchange and consumer checks passed in [run 50696303310, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50696303310) (jobs [156434794559](https://github.com/hvckfy/Rattle-Fang/actions/runs/50696303310/job/156434794559) and [156434794512](https://github.com/hvckfy/Rattle-Fang/actions/runs/50696303310/job/156434794512)). Source package and archive reproduction passed in [run 50696303258, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50696303258), and benchmark, docs, and site checks also passed.
  - **Planned:** An independent REST example, JSON codec evaluation, typed binding, and schema validation remain planned.
  - **Scope:** Evaluate JSON serialization/deserialization, request binding, input validation, and handler-level test APIs against pinned Rattle sources and verified library behavior. Add only small composable facilities whose ownership, bounds, errors, and proof obligations are supportable; avoid speculative reflection, unsupported packages, and unnecessary dependencies. Add an executable REST example demonstrating routes/groups, middleware, owned application state, validation, and concurrent serving.
  - **Dependencies:** FANG-012, FANG-014, FANG-015, FANG-018, FANG-028, FANG-033.
  - **Acceptance:** Hosted consumer tests cover valid and malformed input, size/count boundaries, validation failures, middleware order, state isolation, and handler assertions. The example builds and runs as an independent consumer using the documented API. If typed codecs, binding, or handler-test primitives cannot be supported safely, record the exact upstream limitation and defer only that capability rather than claiming it exists.

## MVP non-goals

- Production readiness or support guarantees for Fang or Rattle.
- Compatibility with Rust frameworks or packages.
- Desktop, mobile, or graphical interfaces.
- Hosting, deployment orchestration, or managed services.
- Public API stability before the MVP is complete.
- macOS builds.
