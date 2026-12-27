# Fang NATS

An independently versioned optional Core NATS package. The Fang core module does not depend on it. Version 0.1.0 is a development version, not a production-readiness claim.

## Usage

Use the module's `MODULE.bazel` and Bazel 9.3.1 with the proof-enabled pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`. For a checkout-based consumer, declare `bazel_dep(name = "fang_nats", version = "0.1.0")` and a local path override to this package, then use `@fang_nats//:fang_nats` as a target dependency. No foreign dependencies are present in the native module. The package is not a published registry module and is newer than the v0.1.0 core source tag.

```rust
use fang_nats::{Client, Credentials, Options};
use std::net::SocketAddr;
use std::time::Duration;

let address: SocketAddr = "127.0.0.1:4222".parse()?;
let options = Options::new(Duration::from_secs(3))?
    .with_credentials(Credentials::user_password(user, password)?);
let mut client = Client::connect(address, &options)?;
let subscription = client.subscribe(b"example.*", None)?;
client.publish(b"example.one", None, b"hello")?;
client.flush()?;
let message = client.receive(subscription)?;
client.unsubscribe(subscription)?;
```

Supply credential bytes through the application's secret management. See the [real backend integration](tests/backend.rt) for executable examples of independent publisher/subscriber connections, queue group, request/reply, and explicit reconnect. Use a fresh unique reply subject for each request; raw NATS subjects do not authenticate the publisher. Subscription tokens are bound to a non-reused connection identity within the process. A token from another client or a previously closed session is rejected even when the numeric wire SID matches.

## Semantics

The client implements bounded INFO/CONNECT handshake, PING/PONG, PUB/SUB/UNSUB, MSG/HMSG decoding, explicit user/password or token authentication, and synchronous request/reply. PUB is not acknowledged delivery; flush waits for a NATS server PONG and does not guarantee receipt by another application. A header status 503 with empty payload on a request is reported as `NoResponders`. Incoming headers are exposed as bounded raw bytes and an optional parsed status; outgoing HPUB, NKeys/JWT, discovery/failover and mutual TLS are not implemented. Remote authenticated TLS-first is available in the separate optional [OpenSSL adapter](tls/README.md); the native client refuses non-loopback endpoints and TLS-required metadata. Local plaintext credentials are visible to the local transport, so use only a trusted local server or externally authenticated local proxy. The generic secure connector supports an already authenticated TLS-first stream and does not provide TLS itself. No fallback to plaintext and no automatic credential-memory zeroization.

Each operation uses an absolute monotonic deadline from 1 ns to 60 s; connect includes handshake, and request includes subscription, flush, publish and reply. This synchronous client performs no background I/O. Call receive or flush sufficiently often to process incoming PINGs; an idle server may close the connection. Timeouts, malformed frames, disconnect, server error, and queue overflow close the connection, clear subscriptions and discard pending messages. A later explicit connect is a fresh session; no replay, subscription restoration, or automatic reconnect. A failed publish or request may already have reached the server. Core NATS is best-effort, not persistent delivery.

## Limits

- Printable ASCII subjects at most 256 bytes; wildcard tokens are accepted for subscriptions only. Credentials are printable ASCII of at most 128 bytes per field.
- Incoming and outgoing payloads at most 1 MiB, including incoming headers; outgoing payloads also respect the advertised server limit. Header sections and control lines at most 16 KiB.
- Each INFO or consumer metadata document holds at most 16 KiB, 16 object or array levels and 1,024 values. The root counts toward both structural limits.
- At most 32 subscriptions, 64 queued messages, and 4 MiB of queued subject/reply/header/payload bytes. Object overhead and one incoming transient frame are additional. A full queue closes the connection and returns explicit backpressure rather than allowing unbounded growth or silently dropping data.

## INFO and consumer metadata

The [document parser](src/info.rt) accepts one UTF-8 object with optional JSON whitespace on either side. A second value, a trailing comma or any other suffix fails. Every object, array, string, number, Boolean and null consumes one value. Keys do not consume a value. The depth limit counts only containers. [Loop invariants](proofs/Invariants.antt) relate the remaining slice and shared value budget to the [document grammar](specs/Info.antt). Every successful step consumes bytes, and each recursive call uses one fewer available nesting level.

[Fang’s core JSON parser](../../src/json.rt) accepts one JSON value up to 64 KiB and 32 levels deep. Both parsers validate UTF-8, surrogate pairs and JSON number syntax. Core field lookup decodes key escapes. The NATS parser requires an object with stricter size and key rules. The [application check](examples/consumer/metadata_check.rt) compares key handling and a CONNECT token containing every printable ASCII byte with core field lookup, quoting and decoding. This is a sample comparison. The independent package has no dependency on Fang and makes no claim of parser equivalence.

The [scanner](src/lex.rt) checks the integer part, fraction and exponent without converting ignored numbers. A leading zero must be the entire integer part, and a decimal point or exponent needs following digits. Strings reject raw bytes below 32. Ignored strings and keys within ignored subtrees allow JSON escapes, with a high surrogate escape immediately followed by a low surrogate escape. Keys at either root and in the direct consumer configuration must be unescaped. This also rejects an escaped spelling of a recognized name alongside its literal spelling. All recognized string values are compared byte for byte without escapes.

- The [field rules](specs/Metadata.antt) require a unique Boolean for each present `headers`, `auth_required`, `tls_required` or `tls_verify` field. A present `max_payload` must be a positive integer accepted by the [wire decimal parser](src/tokens.rt). The stored value is capped at 1 MiB. The initial handshake also requires this field to be present.
- A consumer response must have the consumer-info response type, the requested stream and consumer names, and one configuration with a matching durable name and explicit acknowledgement policy. A configuration name, if supplied, must match. Delivery subject and group must be absent or empty. An error field or true `push_bound` rejects the response. Duplicate recognized fields fail even when the values agree.
- Unknown fields may repeat. A skipped subtree still has to parse within the shared limits and cannot supply or overwrite any recognized value. Earlier versions could ignore malformed UTF-8, an unpaired surrogate escape, a contradictory configuration name or a true push binding.

[Credentials](src/credentials.rt) are checked again at CONNECT assembly, including variants constructed directly. Each value needs 1–128 bytes from space through tilde. Double quotes and backslashes receive a single leading backslash. The private append reserves 532 bytes for two maximally escaped fields and one more for the closing brace. Failure leaves the existing buffer unchanged. This limit excludes the final command delimiter.

[Boundary cases](src/info_tests.rt), [socket peers](tests/faults.rt) and [proof controls](tests/check_frame_proofs.py) exercise these contracts. The [native hosted gate](https://github.com/hvckfy/Rattle-Fang/actions/runs/51551450017/job/159324261057) at `64c6acbb5a88e42bc734ba46dd7dbb27a57389e1` passed the protocol, fault peer, authenticated Core NATS, token, JetStream pull/ACK/NAK/redelivery and independent metadata/consumer checks on NATS 2.14.11. The proof controls produced 105 intended refusals and four accepted equivalents. Both [TLS](https://github.com/hvckfy/Rattle-Fang/actions/runs/51551450123) and [mixed](https://github.com/hvckfy/Rattle-Fang/actions/runs/51551449921) provider checks passed with their existing conditional verdicts. The contracts assume the pinned compiler, library, runtime and sufficient memory. Consumer identity concerns the response received at bind time. The broker may change later. [Session ownership (#355)](https://github.com/hvckfy/Rattle-Fang/issues/355), [message acknowledgement and delivery state (#353)](https://github.com/hvckfy/Rattle-Fang/issues/353), transport security and credential erasure are outside these contracts.

## Single-frame contracts

The [decoder](src/protocol.rt) reports the byte count through the final CRLF of one frame. Keep the remaining bytes for the next call. The [line scanner](src/lines.rt) returns `Incomplete` while awaiting a control delimiter, including after a trailing CR. A lone LF or CR followed by a different byte is a protocol error. The first ordinary byte beyond 16 KiB is a limit error even without a delimiter. Earlier versions could report `Incomplete` for a final LF or an extra undelimited byte, and `Limit` for a malformed two-byte delimiter at the cap. A short declared body remains incomplete until the entire body and two trailer bytes are available.

[Subject and number contracts](src/tokens.rt) use nonempty dot-separated tokens of printable ASCII above space. A subscription permits `*` as a complete token and `>` only as the final complete token. Received names and PUB addresses are literal. Decimal fields have 1–20 digits including leading zeros. Overflow above the unsigned 64-bit limit fails, and subscription IDs must be positive. Outgoing PUB emits the decimal length of the exact payload, including any NUL, CRLF or non-ASCII bytes.

The [control grammar](specs/Control.antt) accepts case-insensitive operation names with space or tab between fields. HMSG declares a header length from 12 through 16,384 bytes within its total. The [header parser](src/headers.rt) requires `NATS/1.0`, an optional three-digit status from 100 to 999 with optional description, CRLF-terminated fields and a final blank line at the declared boundary. It preserves the raw header separately from the binary payload. The streaming client uses the same control and body functions and allocates the declared body plus two bytes only after control validation.

The [frame specification](specs/Lib.antt) relates the value, consumed count and unread suffix on success and identifies the error on failure. See the [loop invariants](proofs/Invariants.antt), [decimal width bound](proofs/Lib.antt), [targeted changes](tests/check_frame_proofs.py) and [fault cases](tests/faults.rt). The [native job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51491887697/job/159129504422) at `b9f1f3b5ce54140900567059f7cedc16785da9a5` checked `//:fang_nats`, passed `//:protocol_test`, ran the four fixtures with NATS 2.14.11 and local peers, and built and ran the independent application. With the contracts fixed, the equivalent guard built and 56 source defects plus a weakened decimal invariant failed at the intended production theorems. Four decoder changes failed the named wire clause. The Rust-dialect driver contracts concern normal returns. They assume the pinned compiler, standard library and sufficient memory. Network reads, timeouts, INFO JSON, subscription ownership and broker semantics remain outside this statement.

The four [integration binaries](tests/BUILD.bazel) live in a separate Bazel package. Their original root labels remain aliases. For example, building `//:fault_integration` produces `bazel-bin/tests/fault_integration`. The [workflow](../../.github/workflows/fang-nats.yml) checks that each executable verdict reads both the fixture theorem and the checked library typing result. The proof controls also build just the fault fixture with an equivalent library change and require the dependent build to fail when the decimal invariant is weakened. The native targets declare no foreign assumptions. The [TLS fixture](tls/BUILD.bazel) passed with [both providers](https://github.com/hvckfy/Rattle-Fang/actions/runs/51491887541/attempts/1), conditional on ten OpenSSL FFI contracts. The [mixed consumers](https://github.com/hvckfy/Rattle-Fang/actions/runs/51491887505/attempts/1) passed with their existing adapter assumptions.

The hosted fixture starts a digest-pinned NATS 2.14.11 server with JetStream enabled and exercises Core NATS with independent username/password and token authentication fixtures; no real user credentials or external services are used. At this development stage, wider server compatibility, cluster/failover and exactly-once behavior are not claimed.

The official [NATS client protocol](https://docs.nats.io/reference/protocols/client) and [JetStream API](https://docs.nats.io/reference/jetstream/api/) are the protocol references. The maintained [official Rust client](https://github.com/nats-io/nats.rs) targets Rust and has not been verified as a Rattle-compatible, proof-enabled module. No maintained Rattle-compatible NATS package was identified in the community registry. This package implements the wire protocol independently; it imports no existing client code.

## Durable JetStream pull consumers

For a server-provisioned stream and durable consumer, use `DurablePull::bind` with the stream and consumer names and a fresh reply subject. Bind validates the server's bounded consumer-info JSON, exact names, durable configuration, pull rather than push delivery and explicit acknowledgement policy. Names are restricted to 64 ASCII alphanumeric, underscore or hyphen bytes. Both the bound consumer and each delivery carry the private non-reused connection identity. Fetch, ACK and NAK reject a foreign or stale connection before transmitting; a closed connection returns Closed. Reconnect requires a fresh bind and refetch. A rejected ACK/NAK consumes the delivery handle without acknowledging it, leaving the server's redelivery policy in effect. The adapter does not create, update or delete server resources; configure stream retention, ack wait, maximum outstanding acknowledgements and permissions on the server.

```rust
let durable = DurablePull::bind(&mut client, b"EVENTS", b"worker", inbox1)?;
if let Some(delivery) = durable.fetch(&mut client, inbox2)? {
    // Process the payload idempotently; keep application effects separate from ACK.
    delivery.ack(&mut client, inbox3)?;
}
```

Import `DurablePull` from `fang_nats`. Use a unique reply subject for each request and permission-isolate it from unrelated publishers. Fetch requests one currently available message (`batch: 1`, `no_wait: true`), so no pending pull is retained when the server has no message. Empty status 404 returns `None`; other status errors are not silently ignored. The client validates the returned acknowledgement subject's stream/consumer and bounded numerical metadata. ACK consumes the delivery handle and waits for an explicit server acknowledgement response. NAK consumes it, requests redelivery and flushes under one absolute deadline; PONG is not confirmation of durable state. An acknowledgment timeout may mean that the server processed it but the confirmation was lost. Dropping a delivery or disconnecting does not acknowledge it. The server may redeliver according to its configured policy; applications must be idempotent. Even on the same connection a late ACK can be applied after redelivery; do not infer exactly-once processing or deduplicated side effects. No exactly-once guarantee, automatic replay, background pull, batch fetch, stream administration or JetStream publish-ack abstraction is claimed.

The independent [Fang application example](examples/consumer/publish_example.rt) builds with the same Rattle toolchain and runs an HTTP POST route that publishes an event to the isolated NATS fixture; a separate subscriber checks delivery. The example uses a synchronous connection per request and does not imply nonblocking handlers or recommended production pooling. A successful publish flush confirms server processing, not end-to-end subscriber delivery.

The [JetStream fixture](tests/jetstream.rt) provisions an isolated stream and explicit-ACK durable consumer, verifies foreign-client fetch/ACK/NAK rejection, stale delivery and binding rejection, NAK/redelivery, failed ACK on a closed client, reconnect/redelivery, confirmed ACK and no further delivery, and rejects non-explicit consumer policy. The fixture uses the same pinned service and bounded proof-enabled client.

The separate [TLS-first fixture](tls/tests/backend.rt) also exercises durable binding, one-message pull and confirmed ACK over an authenticated connection. The [native/Fang integration run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51155626317) and [authenticated TLS-first integration run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51155626335) passed on exact `0558e107`, with real pinned NATS 2.14.11 and explicit OpenSSL foreign assumptions in the TLS job.
