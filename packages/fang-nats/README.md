# Fang NATS

An independently versioned optional package for the NATS wire protocol. The Fang core module does not depend on it. Version 0.1.0 is a development version, not a production-readiness claim.

The first slice implements bounded binary-safe PUB encoding and server-frame decoding, including MSG, HMSG, and headers/status replies. The codec permits printable ASCII subjects of at most 256 bytes, payloads including headers of at most 1 MiB, header sections of at most 16 KiB, and control lines of at most 16 KiB. It rejects malformed sizes, framing and wildcard misuse. It does not interpret INFO JSON or establish connections yet.

The package is pinned to Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1. Its hosted checks use the proof-enabled compiler's Rust dialect for memory safety, not a functional correctness proof of the NATS protocol. No foreign dependencies are present.

The official [NATS client protocol](https://docs.nats.io/reference/protocols/client) and [JetStream API](https://docs.nats.io/reference/jetstream/api/) are the protocol references. The maintained [official Rust client](https://github.com/nats-io/nats.rs) targets Rust and has not been verified as a Rattle-compatible, proof-enabled module. No maintained Rattle-compatible NATS package was identified in the community registry. This package implements the wire protocol independently; it imports no existing client code.

Planned connection, subscription, request/reply, bounded backpressure, authentication, TLS and JetStream durable pull consumers remain in [issue #265](https://github.com/hvckfy/Rattle-Fang/issues/265).
