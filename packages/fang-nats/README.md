# Fang NATS

An independently versioned optional Core NATS package. The Fang core module does not depend on it. Version 0.1.0 is a development version, not a production-readiness claim.

## Usage

Use the module's `MODULE.bazel` and Bazel 9.3.1 with the proof-enabled pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`. For a checkout-based consumer, declare `bazel_dep(name = "fang_nats", version = "0.1.0")` and a local path override to this package, then use `@fang_nats//:fang_nats` as a target dependency. No foreign dependencies are present in the native module. The package is not yet a published registry module.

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

The client implements bounded INFO/CONNECT handshake, PING/PONG, PUB/SUB/UNSUB, MSG/HMSG decoding, explicit user/password or token authentication, and synchronous request/reply. PUB is not acknowledged delivery; flush waits for a NATS server PONG and does not guarantee receipt by another application. A header status 503 with empty payload on a request is reported as `NoResponders`. Incoming headers are exposed as bounded raw bytes and an optional parsed status; outgoing HPUB, NKeys/JWT, discovery/failover and mutual TLS are not implemented. Remote TLS is a separate planned adapter; the native client refuses non-loopback endpoints and TLS-required metadata. Local plaintext credentials are visible to the local transport, so use only a trusted local server or externally authenticated local proxy. The generic secure connector supports an already authenticated TLS-first stream and does not provide TLS itself. No fallback to plaintext and no automatic credential-memory zeroization.

Each operation uses an absolute monotonic deadline from 1 ns to 60 s; connect includes handshake, and request includes subscription, flush, publish and reply. This synchronous client performs no background I/O. Call receive or flush sufficiently often to process incoming PINGs; an idle server may close the connection. Timeouts, malformed frames, disconnect, server error, and queue overflow close the connection, clear subscriptions and discard pending messages. A later explicit connect is a fresh session; no replay, subscription restoration, or automatic reconnect. A failed publish or request may already have reached the server. Core NATS is best-effort, not persistent delivery.

## Limits

- Printable ASCII subjects at most 256 bytes; wildcard tokens are accepted for subscriptions only. Credentials are printable ASCII of at most 128 bytes per field.
- Incoming and outgoing payloads at most 1 MiB, including incoming headers; outgoing payloads also respect the advertised server limit. Header sections and control lines at most 16 KiB.
- INFO metadata parser: at most 16 object/array levels, 1024 values; duplicate recognized keys and escaped top-level keys are rejected.
- At most 32 subscriptions, 64 queued messages, and 4 MiB of queued subject/reply/header/payload bytes. Object overhead and one incoming transient frame are additional. A full queue closes the connection and returns explicit backpressure rather than allowing unbounded growth or silently dropping data.

The hosted checks use the proof-enabled compiler's Rust dialect for memory safety, not a functional correctness proof of the NATS protocol. The hosted fixture starts a digest-pinned NATS 2.14.11 server with JetStream enabled and exercises Core NATS with independent username/password and token authentication fixtures; no real user credentials or external services are used. At this development stage, wider server compatibility and JetStream behavior are not claimed.

The official [NATS client protocol](https://docs.nats.io/reference/protocols/client) and [JetStream API](https://docs.nats.io/reference/jetstream/api/) are the protocol references. The maintained [official Rust client](https://github.com/nats-io/nats.rs) targets Rust and has not been verified as a Rattle-compatible, proof-enabled module. No maintained Rattle-compatible NATS package was identified in the community registry. This package implements the wire protocol independently; it imports no existing client code.

Planned authenticated TLS and JetStream durable pull consumers remain in [issue #265](https://github.com/hvckfy/Rattle-Fang/issues/265).
