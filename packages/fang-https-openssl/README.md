# Optional Fang HTTPS server

This independent 0.1.0 experimental package links OpenSSL for HTTPS serving. It is not part of Fang's core and is not a published registry package. Use the [shared optional provider](../fang-openssl-backend/README.md), default isolated static OpenSSL 3.5.10 or explicit consuming-root system compatibility mode, and use the official prebuilt Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1. The underlying [HTTPS evaluation](../../docs/HTTPS_EVALUATION.md) records the dependency and trust decision.

## Serving boundary

`HttpsServer::bind` takes a numeric socket address, validated Fang server configuration, active call limit (1–64), positive handshake timeout (at most 60 s), bounded leaf-first PEM certificate chain (1 MiB, at most 16 certificates; a CA certificate is not allowed as the leaf) and unencrypted PKCS#8 private key (64 KiB). It checks the credentials before binding. Exactly framed headerless PEM blocks, fully consumed DER, valid dates, TLS-signing leaf use, OpenSSL provider-supported private/public key pairwise validation, CA basic constraints and purpose, adjacent issuer signatures, and issuer path-length constraints are checked. Embedded NUL, malformed blocks and trailing non-whitespace are rejected. This is structural validation of the supplied chain, not PKIX trust or hostname validation: clients choose trust anchors, verify identity and may reject even structurally accepted chains. The caller reads the key/chain from a trusted source, controls file permissions and erases its original key bytes; no file reading or interactive passphrase callback exists in the package. Port zero requests an OS-assigned port; `local_addr` reports it. The listener requests the configured backlog using the same Linux contract as native Fang.

`HttpsServer::bind_with_keep_alive` takes the same arguments plus a maximum of 2–100 requests per connection. The original bind retains one exchange and Connection: close. A persistent HTTP/1 session completes each response before dispatching the next request, retaining unconsumed bytes from fragmented or pipelined input in the fixed parser buffer. Reuse follows the native HTTP/1 version, Connection options, response disposition and request/response framing. The cap, explicit close, malformed requests, unsupported routes and failed I/O end reuse; no incomplete or rejected request is replayed. A clean close_notify between requests allows normal shutdown. Each follow-up has an idle first-byte budget and fresh total read budget; each response has its separate write budget.

`serve_one(&router)` reserves an active slot before accept, establishes TLS within the handshake deadline starting at accept, and drives the configured number of HTTP/1 exchanges with Fang's own parser, routing, middleware, peer address, limits and serializer. It attempts bounded one-way TLS close_notify and closes the socket. A fatal alert, timeout or peer close may truncate even a locally written response; close_notify is best-effort while the TLS state remains valid. On local TLS failure or an expired handshake deadline it returns HandshakeRejected ([exact order](#result-when-the-handshake-ends)); on exchange/shutdown failure ExchangeFailed (earlier responses may already have completed); on successful exchange and local shutdown attempt Served, not a guarantee of peer delivery. Capacity exhaustion returns WouldBlock before accept. Separate caller workers can share the server by borrowing it or through an Arc; the package does not create workers or queues.

`serve_one_with_stop(&router, &stop)` checks a one-way AtomicBool before accept, handshake admission and each new request dispatch. Idle nonblocking accept checks about every 10 ms, scheduler permitting. A stopped call returns Cancelled; it attempts close_notify if a valid TLS session exists. An already started TLS call can run until its monotonic I/O deadline. A synchronous callback already dispatched must return and may finish its response within the write budget. Once stop is observed, no new request is dispatched; a concurrently set flag may race with an already authorized dispatch. Stop never interrupts a foreign operation on a borrowed descriptor; there is no hard stop deadline for callbacks. The original serve_one uses a longer idle poll without cancellation.

### Result when the handshake ends

After the foreign handshake returns, the server compares the time since accept with the handshake timeout and then reads the stop flag once. **An observed stop comes first**, so the result does not depend on whether TLS completed, failed or ran out of time:

| TLS handshake | Stop observed | Stop not observed |
| --- | --- | --- |
| Completed in time | `Cancelled`, close_notify | HTTP starts |
| Completed at or beyond the deadline, or the second elapsed sample decreased | `Cancelled`, close_notify | `HandshakeRejected`, close_notify |
| Failed, timed out or not started because no time was left | `Cancelled` | `HandshakeRejected` |

Only one cell starts HTTP. The three cells with close_notify make one attempt, bounded by the smaller of `write_timeout` and 100 ms, so a call can hold its slot for that long after the handshake deadline. The deadline itself never moves. If the foreign call itself sees the deadline pass, it discards the TLS state and counts as timed out, so there is no close_notify. A failed read of the monotonic clock returns an error and closes the session. A stop set after the flag is read is seen at the next check, before dispatch. If the foreign session cannot be created after the check that follows accept, the result is `HandshakeRejected`.

[`handshake::refusal`](src/handshake.rt) requires successful establishment,
ordered elapsed samples, a remaining budget of at most 60 seconds and no
observed stop to admit HTTP. The same module specifies the bind and
credential size limits, the amount left at the first handshake call,
read and write counts, and the exact slot and generation transitions.
Releasing an owned slot count clears that count. A second release with
the consumed count cannot remove a new reservation. Publication exchanges
the old and admitted handles while the lock is held. A rejected candidate
leaves the old handle in place. Both listeners drop the retired context
after unlocking. The native registry and OpenSSL keep the generation
alive for previously admitted sessions.

These are contracts on the individual production helpers. They rely on
the caller for lock discipline, drop order, truthful clock and stop
samples, unique native handles and the foreign result codes. The
[unit tests](src/lib.rt) script clock and session outcomes. The
[loopback client](tests/https_integration.py) checks real cancellation,
reuse limits, credential reload and descriptor cleanup.
Run `bazel test --override_module="rattle=$RATTLE_WORKSPACE" //:shim_contracts_test`
in this module with each provider to check the [native boundary](tests/shim_contracts.c).
It exercises nonblocking socket admission, truncated ALPN and PEM,
generation pinning, exhausted identifiers, close during a borrow, poll
interruption and partial or late writes. These tests establish no
theorem about C, the kernel or cryptography.

In synchronous serving, an idle persistent TLS connection occupies its caller until progress, EOF or timeout. All caller workers can be held by idle TLS connections or stalled handshakes, while the listen backlog receives pending connections. This is not the native readiness scheduler or an asynchronous server. The caller owns lifecycle and worker count. Positive-timeout SSL operations own WANT_READ/WANT_WRITE waits and invalidate the foreign handle after a timeout. Kernel readiness alone cannot establish that decrypted TLS bytes, pending control records or write progress are available. The [persistent transport hosted diagnostic](https://github.com/hvckfy/Rattle-Fang/actions/runs/51158880027) at `5e259bc1aca990d1a6773411656d57867f7b65c4` observed a third client's handshake/response delayed 1.202 s while two admitted workers were idle against a 1.2 s configured idle budget; this is a synchronous occupancy observation, not an HTTPS throughput benchmark.

## Readiness and completion

`HttpsServer::run_ready` exclusively owns an existing bound listener until a one-way stop. It uses its validated credentials, connection cap, handshake timeout and keep-alive policy. Concurrent `serve_one` calls return `WouldBlock`. Supply a [completion budget](../../docs/ASYNC_HANDLERS.md#owned-result-completion) to enable the same compiled completion routes and application coordinator used by native HTTP/1.

```rust
use fang::CompletionConfig;
let limits = CompletionConfig { extra_count: 2, initialized_bytes: 37120 };
server.run_ready(&router, &stop, Some(limits))?;
```

This example allows two simultaneous 1,024-byte result ceilings on a listener with at least two slots. Choose fewer grants than slots to leave room for unrelated work. A result keeps its original count and byte charge from before handoff through serialization and the last write. A cancelled sender still holds its charge until dropped. The receiver waits on its own eventfd until the earlier of the handler and read deadlines. A TCP reset, producer abandonment, expiry or stop cancels delivery. A TCP write-half close alone is ambiguous. A stale event has no authority over a replacement slot.

The owner advances at most one 16 KiB application I/O step per runnable connection per round. Each connection has one such input buffer, the bounded HTTP parser, at most one buffered request or response and its TLS state. Kernel buffers, OpenSSL storage and user allocations are outside the completion byte ledger. The owner checks stop and expiry between turns, waiting at most 10 ms in epoll. All inline callbacks must return promptly. The readiness driver refuses synchronous reader and producer routes, WebSockets and legacy timer or socket continuations. The synchronous APIs remain available separately.

Zero timeout inside the existing eight-import shim selects one nonblocking TLS attempt. Both WANT directions retain the TLS handle and the exact operation, offset and byte slice. Continued progress is attempted before sleeping, including when OpenSSL already holds plaintext. Successful final responses use bounded one-way `close_notify`. Failed sessions and stop discard the handle without retrying application bytes or issuing another response. No TLS dependencies enter native Fang.

### Binary transfers

Register [binary routes](../../docs/DESIGN.md#nonblocking-binary-streams) on the same router. Call `server.run_ready(&router, &stop, None)?` when no response-completion issuer is needed. `BinarySignal::notify` wakes an application wait without lending the socket to the producer. Socket waits preserve exact OpenSSL retry buffers. Each binary slot adds one wake descriptor and at most one 16 KiB output payload plus framing. The [fixture](tests/fixture.rt) also serves the same routes over ordinary TCP. See [measurement instructions](../../docs/benchmarks.md#http1-readiness-comparison).

### Parked event streams

Register GET and HEAD with `RouterBuilder::add_pattern_with_binary` and
return `ReadyEvents::new` on the HTTP/1.1 readiness listener. Each open
subscription occupies a connection slot, a wake descriptor, a bounded
event queue and the binary transport buffers. Reserve additional slots
for ordinary requests. The publisher queues complete UTF-8 data events.
It can retry a busy or full queue outside the network callback. Dropping
the publisher lets the owner drain accepted events before the terminal
chunk. Explicit cancellation, timeout, reset and shutdown can truncate
the response. A successful publication gives no delivery guarantee.
Use `send_event` with an `EventId` to let a browser
[resume after a disconnect](../../docs/DESIGN.md#resume-after-a-disconnect).

The [parked fixture](tests/fixture.rt) runs one TCP owner and one TLS
owner with six slots each. The [client](tests/https_integration.py) uses
20 connections per transport. It parses event frames, disconnects after a
complete event and resumes with its ID, including an event that a full queue
refused. It checks HEAD and HTTP/1.0, idle expiry, two queued events of up to
17 encoded bytes, overflow, exact ordered chunks, eight ordinary requests
alongside active and idle subscriptions, peer reset, cancellation and
shutdown. It compares the server thread set while waiting and checks
descriptor recovery before process exit. These are functional checks. The
[mixed benchmark](bench/mixed/README.md) retains its separate binary and
completion workloads.

## Wakeable HTTPS workers

Use a Fang checkout with [wakeable shutdown](../../docs/DESIGN.md#wakeable-shutdown) and the HTTPS package from the same commit. Create one `fang::Shutdown::new()?` before starting workers. Pass it by reference to each `server.serve_one_with_shutdown(&router, &shutdown)` call. On `Outcome::Cancelled`, leave the loop. Call `shutdown.stop()?` from the controlling thread to wake all idle acceptors, then join the workers. A stopped control stays stopped.

Each idle acceptor starts with 12 quiet listener polls of 10 ms each. New admissions restart the count. If a session is still active at the twelfth quiet poll, the window can extend once to 30 polls. The acceptor then waits for listener readiness or the shared stop event. The window counts completed polls, so these times are approximate. Session counters are scheduling hints only. This avoids periodic wakeups during extended quiet periods without counting each TLS read or write.

The shared control costs one Linux descriptor. A worker already serving a connection remains occupied. Handshake, read and write deadlines, dispatch checks and cancellation outcomes follow `serve_one_with_stop`. That flag-based call continues to poll. The [Linux VM comparison](https://github.com/hvckfy/Rattle-Fang/issues/640) covers idle and active listeners. Its results do not set a latency or memory bound.

## Streaming over HTTPS

The server uses Fang's `serve_streaming_http1_repeated` with the same router as the native HTTP/1 listener. Both `bind` and `bind_with_keep_alive` accept streaming routes. The two public `serve_buffered_http1` drivers still reject reader routes and never run response producers. They return the fixed HTTP/1.0 501 for an HTTP/1.1 stream draft or a HEAD stream draft on either HTTP version. Non-HEAD HTTP/1.0 stream drafts instead reach the native fixed 500 policy before that transport refusal. This applies to SSE as well as `Response::stream`. These buffered-only entry points are distinct from the streaming driver used by `HttpsServer`.

- `App::route_with_reader` reads fixed-length and chunked request bodies incrementally. An absent body or a length of zero gives the handler an exhausted reader. `BodyLimits` sets the decoded byte limit and total body time. The server's idle timeout still bounds each wait. An oversized declared body returns 413 before dispatch. Invalid or oversized chunks discovered by the reader yield 400 or 413. A handler that leaves input unread ends reuse.
- `Response::stream` and `Response::sse` send terminal HTTP/1.1 responses. Each chunk or encoded event must fit `response_body_limit`. The response head and all writes share one `write_timeout` (five seconds by default). Set it for the full transfer or reconnect long-running event streams. A slow peer blocks the serving worker. Failed writes and producer errors end the connection without a successful final chunk.
- [`Response::stream_with`](../../docs/DESIGN.md#streaming-and-server-sent-events) accepts an explicit payload-bearing status, optional `Content-Length` through 1 TiB, idle and total limits through one day, and cooperative cancellation. A declared length replaces chunk framing and also appears on HEAD. Empty or fully received fixed responses remain complete at the HTTP layer on a late failure. The listener reports `ExchangeFailed` and sends no next response.
- A HEAD handler returning a stream sends only the response head without chunk framing. No producer runs. An HTTP/1.0 non-HEAD stream response follows Fang's native 500 policy. HTTP/1.0 is not an ALPN choice.

The synchronous handler finishes its input work before the producer starts. A streaming upload followed by an ordinary response can reuse the connection if the body is complete and normal reuse rules permit it. A streaming response closes it. A shared `ServerConfig.request_body_budget` remains unsupported. Bound buffered bytes per request and limit concurrent workers. Application allocations and TLS buffers also consume memory.

[Owned deferred responses](../../docs/ASYNC_HANDLERS.md) still return 501 without running the continuation. WebSocket upgrades and arbitrary asynchronous handlers remain unsupported by this HTTP/1 TLS transport; the separate H2-only candidate below does not modify it.

## Credentials and transport policy

TLS 1.2 and 1.3, ECDHE authenticated cipher suites for TLS 1.2 and standard TLS 1.3 suites only; OpenSSL's security level is at least 2. Isolated mode uses the reviewed classical group/signature policy; no implicit post-quantum negotiation. System mode intersects the inherited protocol bounds and cipher preferences with the server policy, retains a smaller inherited certificate-list cap, does not replace inherited groups or signatures, and rejects an empty intersection or requested inherited client-certificate authentication (mTLS is not implemented). Disable renegotiation, compression, resumption and early data. The listener accepts no plaintext fallback or client certificate authentication. ALPN selects only http/1.1 from an offered list, rejects an incompatible nonempty list and allows HTTP/1.1 when there is no ALPN extension. This HTTP/1 target does not provide SNI certificate selection, mTLS, ACME or HTTP/2.

`reload(chain, key)` validates a complete immutable replacement before publication. Failed reload leaves the previous certificate in service. OpenSSL sessions retain a reference to their admitted context; a new handshake uses the new context. One reload candidate is allowed at a time; no retired-context history is retained. The caller invokes reload explicitly with a coordinated replacement pair. Load errors and I/O errors are fixed categories; OpenSSL error strings, keys and credential bytes are not sent to clients.

The private foreign functions use numeric context and session handles; no C pointer is exposed. Rattle owns TCP and drops it only after releasing its foreign session; OpenSSL holds no ownership of that descriptor. Timeouts use monotonic deadlines with finite nonblocking socket operations. OpenSSL certificate parsing, cryptographic work, internal allocations, scheduling and the operator's key management remain trusted. The proof-enabled verdict names only the private server FFI assumptions; it is not a theorem about C or OpenSSL, cryptographic security, hard memory residency, or production suitability.

## Explicit H2-only TLS listener (experimental candidate)

[#403](https://github.com/hvckfy/Rattle-Fang/issues/403) adds a separately selected HTTPS variant with a source-level H2-only listener. The historical draft passed both provider jobs but not the required paired performance comparisons. Fresh exact-head qualification of the reconciled candidate is required; the verified HTTP/1 history below does not verify this H2 variant. The original HTTP/1 `HttpsServer` target and its current synchronous streaming behavior remain available. No same-port HTTP/1.1 + H2 negotiation, h2c upgrade or plaintext fallback; dual ALPN is tracked separately in [#525](https://github.com/hvckfy/Rattle-Fang/issues/525).

Use the existing optional module and dependencies, but select `@fang_https_openssl//h2:fang_https_openssl` **instead of** `@fang_https_openssl//:fang_https_openssl`. They are alternative targets with one crate identity and must not both be linked. The H2 variant retains `HttpsServer` for separate HTTP/1 endpoints and adds `H2TlsIdentity` and `H2TlsServer`. It uses the same reviewed shared OpenSSL provider (isolated by default; system compatibility is explicit). It does not change ordinary `fang` or require another library. A proof-enabled consumer needs `fallback = False`, `cc_deps = []`, `foreign_stack = 524288` and the fourteen exact `fang_https_openssl::ffi::...` contracts listed by the [H2 variant build](h2/BUILD.bazel); the original H1 variant retains its eight contracts. Do not mix the two variants or replace the exact import list by a wildcard.

```rust
#![dialect(Rust)]

use fang::{App, Http2Config, Response};
use fang_https_openssl::{H2TlsIdentity, H2TlsServer};
use std::{io, net::SocketAddr, sync::atomic::AtomicBool};

fn serve(chain: &[u8], key: &[u8]) -> io::Result<()> {
    let identity = H2TlsIdentity::new(chain, key)?;
    let address: SocketAddr = "127.0.0.1:8443".parse().unwrap();
    let server = H2TlsServer::bind(address, Http2Config::default(), identity)?;
    let mut app = App::new();
    app.get(b"/healthz", |_, _| Response::text("ready"))?;
    let router = app.into_router()?;
    server.run(&router, &AtomicBool::new(false))
}
```

This is the candidate API shape, not a released or independently executed example. The caller supplies bounded leaf-first PEM and unencrypted PKCS#8 credentials as above, controls file permissions and erases its original key bytes. `H2TlsIdentity::new` validates before bind; `reload` validates a full replacement and publishes one immutable generation at a time. Clone the identity handle before passing it to `bind` if the caller needs reload while serving. Established/admitted SSL sessions pin the original context. The caller owns the stop flag; the example runs until an external stop or failure. Client trust anchors and hostname/SAN verification remain the client's responsibility; no mTLS, ACME or SNI credential selection is introduced.

The H2-only listener requires exact negotiated `h2` after the TLS handshake before any HTTP/2 dispatch. Offering both `h2` and `http/1.1` selects h2 in either order; absent ALPN and incompatible-only lists are rejected, without fallback. TLS 1.2 ECDHE/AEAD and the existing three TLS 1.3 suites intersect configured provider policy; verification rejects negotiation outside that set. No early data, resumption, renegotiation, compression or implicit provider policy widening. The selected provider remains an external security assumption.

The same nonblocking HTTP/2 owner holds the socket, generation, HPACK/frame state and optional SSL handle, with fixed application workers; idle TLS does not retain one application worker. Handshake, active peer and closing share the `Http2Config` slots (1–64). Handshake and partial wire deadline are five seconds, idle deadline 30 seconds; each input turn permits at most 16 TLS step calls, and native frame/byte and application reservations remain bounded. HTTP/2 remains buffered only (64 KiB request/response per stream, 16 streams per connection, 16 MiB logical aggregate reservations). The provider-side H2 stages are 4 KiB input and 16 KiB output per admitted session, separate from that logical body budget; libssl/kernel buffers, native stacks and allocator capacity are not captured by these ceilings. The single owner samples deadlines between calls; neither a TLS call nor synchronous callback is forcibly interrupted.

The approved six added functions are `fang_https_context_alpn_h2`, `fang_https_handshake_step`, `fang_https_read_step`, `fang_https_write_step`, `fang_https_shutdown_step` and `fang_https_pending`. The H2-only private socket BIO borrows a descriptor and uses Linux `send(MSG_NOSIGNAL)` and `recv`; it neither closes the descriptor nor changes global or thread signal policy. One SSL owns the shared BIO reference; the owner frees SSL before its independently owned socket. Stable native buffers across WANT, exact committed write retry and directional/read-cross exclusivity are the adapter contract. Only actual decrypted pending plaintext schedules immediate work; raw buffered TLS data is not itself proof of progress. An authenticated peer close_notify is not unclean EOF. A bounded local close-notify attempt does not establish peer receipt; fatal or ambiguous pending write aborts the transport without another SSL operation. No claims of proved C, OpenSSL, kernel, cryptography, total resident memory, fairness, hard deadlines or TLS gRPC compatibility.

The [candidate dedicated hosted workflow](../../.github/workflows/fang-https-openssl.yml) requires independent CA and DNS/IP SAN, TLS versions/cipher intersections/ALPN, verified HTTP/2 curl and wire clients, real loopback RST and operative BIO EPIPE under default unmasked signal disposition, unclean TCP FIN, KeyUpdate, exact retry/frame and fd/reference lifecycle in both providers; it retains the original H1 checks. The [core owner and mutation gate](../../.github/workflows/http2-tls-owner.yml) and matched uninstrumented H1/H2 comparison remain separate required evidence. Until they pass at the exact head, do not claim protocol conformance or a performance result.

## Hosted verification

The [streaming run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52167814880) at `cbdc46f52cbc20ec0b7eae94ca6dd1a6919deddd` passed with both [system](https://github.com/hvckfy/Rattle-Fang/actions/runs/52167814880/job/161315578898) and [isolated](https://github.com/hvckfy/Rattle-Fang/actions/runs/52167814880/job/161315579506) OpenSSL. Each job checked the conditional build, unit tests and 55 loopback TLS connections. The client received an SSE event before releasing the next one and transferred 67,174,400 bytes in each direction on one session.

The integration fixture also separates body idle and total-time interruption using the existing 1.2 s idle and 3 s body budgets. The dedicated sequential cases compare nonoverlapping elapsed-time windows (idle 0.65–2 s, total 2.5–3.8 s, exclusive upper bounds), actual decoded body progress and the actual Interrupted result. The total-time case requires its last actual decoded progress less than one second before failure. The client must observe no response; a client-side timeout does not count as a successful interruption. These are bounded test tolerances, not revised runtime guarantees. After both sequential connections and server-side assertions finish, the fixture emits a flushed readiness marker and waits for one explicit byte on its private stdin pipe. The streaming mode does the same after its last connection. The client waits a bounded time for the marker: 2 s for the body deadlines and 10 s for the streaming mode, whose ordinary output comes first. A marker that does not arrive fails the test. The client must observe that live process, retain the original descriptor baseline check, and only then acknowledge exit. Unexpected readiness, descriptor-access failure or premature termination fails the test; no descriptor check is skipped or replaced by process exit.

The chunk decoder requires the complete canonical lowercase size line, exact chunk payload and CRLF, including the complete zero-size terminal marker. Its finite synthetic controls never contact a listener. Separate sequential success and deliberate-failure connections check the producer result marker and server exchange outcome directly, alongside the client's complete success framing or one failed chunk with no terminal marker. The extra seven fixed-length connections check HEAD, binary data, idle expiry, both length mismatches and late errors for empty and complete bodies. Eleven readiness connections add cross-session progress during handshake and completion waits, one-grant exhaustion, status and field preservation, HEAD, reuse, cancellation on reset and stop, deadline expiry, producer abandonment and descriptor recovery. The binary profile adds 29 TLS and 29 plaintext connections, including a 67,125,248-byte upload and download on each transport. The composed and parked profiles add 63 and 16 connections respectively per transport. The fixture expects 191 actual HTTPS connections. Fresh hosted results are required before claiming that these strengthened assertions pass.

The [independent fixture](tests/fixture.rt) and [Python TLS client](tests/https_integration.py) exercise actual loopback certificates, TLS 1.2/1.3, incompatible ALPN, no plaintext fallback, invalid certificate inputs, reload and old-session lifetime, bounded stalled handshakes, exact HTTP framing, body limits, fixed and chunked reader routes, a transfer above 64 MiB in each direction, incremental SSE delivery, failed producers, client disconnects and idle deadlines. The conditional build and unit test target are separate from Fang's ordinary native targets. The [initial hosted run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51143598345) at `800468236f846aa44dfff64aa05370495fd10cc3` passed the conditional build, explicit verdict sidecar, unit tests and 24 actual TLS connections. The later exact [hosted verification run 51146879894](https://github.com/hvckfy/Rattle-Fang/actions/runs/51146879894) on `97d23ae1dd50ffe636af25faf538ee7bb43e92b3` passed the conditional verdict and 25 actual HTTPS connections; it verifies the merged hardened buffered pilot, not persistent serving. The initial pilot is merged on the default branch and [#221](https://github.com/hvckfy/Rattle-Fang/issues/221) is complete for that scope. The [persistent HTTPS check](https://github.com/hvckfy/Rattle-Fang/actions/runs/51165122418) at `1533a6be61cee904d26408ab09b4b2f07607613a` passed the conditional verdict, 41 real TLS connections, accept cancellation and descriptor cleanup; this verifies repeated requests, cap, fragmented/pipelined input, credential generations, idle and partial-request deadlines, occupied-worker limitation, empty/absent streaming-request refusal and deferred-continuation refusal. Later changes require their own exact-head hosted checks.

## Hosted transfer measurements

The [paired transport profile](bench/README.md) records ordinary requests, synchronous SSE, pending binary producers and completions, full uploads and downloads, fixed-length responses and actual process streams. It uses disposable Linux loopback clients over both HTTP and HTTPS and saves raw samples, paired summaries, binary hashes and provider evidence. The [smaller TLS diagnostic](../../docs/benchmarks.md#http1-readiness-comparison) remains available separately.

The [Debian transfer results](../../benchmarks/optional/transport.md)
include both the initial run and a repeat after the stream writer changed.
The [mixed HTTP/1.1 results](../../benchmarks/optional/mixed-http.md)
measure short requests alongside upload admission, typed downloads and
delayed completion. Fresh TLS connections include the handshake.
