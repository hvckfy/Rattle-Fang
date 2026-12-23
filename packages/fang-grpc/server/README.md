# Fang unary gRPC server pilot

An experimental optional native package layering the [bounded gRPC wire helpers](../README.md) over Fang's verified opt-in cleartext HTTP/2 listener. The ordinary Fang HTTP framework does not depend on either gRPC module; the pure wire helper package also remains independent. This is a dedicated standalone **unary** router, not an ordinary HTTP/1 route group. It does not negotiate TLS, HTTP/1 Upgrade or browsers, gRPC-Web, streaming RPCs, compression, automatic retry or a production-ready public server.

Build the separate Bazel module on the pinned Linux Rattle toolchain. Register exact case-sensitive service method paths, then run its returned Router on `Http2Server`. The [live fixture](tests/fixture.rt) demonstrates explicit native Protobuf handling; generated [Fang protoc](../../../tools/fang-protoc/README.md) message codecs and method paths can be used in the same callbacks.

```rust
use fang_grpc_server::{Call, CallError, GrpcRouter};

fn echo(_: &Call<'_>, payload: &[u8]) -> Result<Vec<u8>, CallError> {
    Ok(payload.to_vec())
}

let mut rpc = GrpcRouter::new();
rpc.add_unary("/example.Echo/Reflect", echo).unwrap();
let router = rpc.build().unwrap();
```

The registry accepts at most 64 unique validated method paths, no query strings or URI decoding. A dedicated POST wildcard routes only to this registry by exact raw target; a valid unknown method receives HTTP 200 / `UNIMPLEMENTED` with no message. Non-POST requests retain ordinary HTTP 405/404 handling. Missing, duplicate or unsupported content type receives HTTP 415. The dedicated router rejects an HTTP/1 invocation before invoking any callback. Valid gRPC content types are exactly `application/grpc` and `application/grpc+proto`; require exactly one `te: trailers`. Unsupported compression and malformed wire frames receive bounded gRPC status values as documented by the pure codec. No callback runs until the complete buffered request body and one exact message have been admitted.

A callback sees the borrowed message payload and a `Call` with ordered initial custom metadata and cooperative cancellation. The original decoded HPACK initial list (including pseudo-fields) must fit 8 KiB before custom decoding. The transport's validated initial fields have normalized Host and joined Cookie, not pseudo-fields or request trailers. A separate remaining custom budget bounds decoded values and repeated binary metadata. Header duplicates for timeout, content type, compression or TE fail rather than selecting silently. Binary values are opaque, split on commas and decoded with strict padded or unpadded Base64. Credentials are sensitive metadata, never included in default error details.

The deadline is anchored to the moment the connection owner first admits initial HEADERS, before CONTINUATION, body collection, ready wait or worker mailbox. `grpc-timeout` is capped at 30 s; missing uses that cap and zero is already expired. The call deadline is clamped further to the existing transport publication deadline. The callback and wrapper check live monotonic time and the owner-controlled cancellation token. At wrapper entry, immediately after the callback returns, and at final response-draft completion, the wrapper returns status 4 if the RPC deadline has elapsed and the transport can still publish. The HTTP/2 owner independently drops results invalidated by reset, lost connection, drain expiry or its own publication cutoff. The wrapper's shorter RPC deadline is not propagated to the owner after draft completion: completion mailbox delay, HPACK/frame selection, flow-control stalls and wire transmission can extend beyond it. This is not a hard wire-completion deadline. A synchronous callback must cooperate and return; its effects are neither interrupted nor rolled back. If the transport publication cutoff, reset or disconnect prevents completing the stream, a deadline trailer cannot be promised.

Every successful call produces exactly one uncompressed framed response, even for an empty payload, then final `grpc-status: 0` trailers. Errors produce no DATA message and carry status in terminal trailers (separate initial headers/trailers in this bounded transport); public application messages are optional, percent encoded and bounded. `CallError::new(Status)` has no message; `CallError::with_public_message` explicitly admits a safe public string. Internal/unknown failures remain redacted. Returning success as an error is rejected as internal. The supported response compression advertisement is `identity`.

```sh
bazel build //:fixture
python3 -I tests/wire.py bazel-bin/fixture
```

The path-filtered [hosted workflow](../../../.github/workflows/fang-grpc-server.yml) compiles the separate native package and fixture with proofs enabled and exercises live loopback HTTP/2 using an independent bounded stdlib wire client and the runner-installed curl capability (wire message and trailer observation separately reported). It checks fragmented framing, success/errors, ordered binary metadata, deadline expiry before/after handler, reset/disconnect observation, and bounded flow-control/draining. This is not a pinned official gRPC client or full conformance test; #203 remains open for that acceptance gate and any owner-approved dependency. No new dependency is required to build the fixture or the optional server.
