# Fang gRPC wire helpers

An independent experimental native Rattle package for the bounded unary gRPC protocol, not a server. It follows the official [gRPC HTTP/2 protocol](https://grpc.github.io/grpc/core/md_doc__p_r_o_t_o_c_o_l-_h_t_t_p2.html), [status codes](https://grpc.github.io/grpc/core/md_doc_statuscodes.html), [compression guidance](https://grpc.io/docs/guides/compression/), [HTTP/2 field validity](https://www.rfc-editor.org/rfc/rfc9113#section-8.2.1) and [RFC 4648 Base64](https://www.rfc-editor.org/rfc/rfc4648#section-4). The ordinary Fang runtime has no dependency on this module, and the module has no foreign dependency, socket I/O, timer, HTTP/2 server, or compression implementation. The separate [native Protobuf codec](../fang-protobuf/README.md) and [protoc generator](../../tools/fang-protoc/README.md) can provide request and response codecs.

## Wire framing and status

`decode_unary` takes the fully aggregated request body after END_STREAM and returns a borrowed slice of exactly one uncompressed message. A five-byte prefix uses a compression flag and a four-byte network-order length. The maximum message is 65,531 bytes, so a framed message fits 64 KiB, matching the Protobuf codec. Empty message payloads are valid; no message or a complete additional message is a unary cardinality violation (`UNIMPLEMENTED`), truncated or malformed framing, including an incomplete trailing prefix/message, or invalid flags are `INTERNAL`, and an oversized message or aggregate body is `RESOURCE_EXHAUSTED`. Unsupported declared compression with flag 1 yields `UNIMPLEMENTED` (the transport must send supported encodings, here `identity`); a compressed flag with no algorithm or identity is malformed. Flag 0 is uncompressed regardless of the declaration. `encode_unary` always emits flag 0.

`StatusTrailers` provides decimal `grpc-status` values including successful status, and an optional public `grpc-message`. Percent escaping covers UTF-8 bytes outside printable ASCII, plus spaces and the percent sign (avoiding invalid HTTP/2 leading/trailing whitespace), using uppercase hexadecimal. Public messages over 1,024 UTF-8 bytes are rejected, not truncated, and callers can fall back to status-only. Internal and unknown failures remain redacted even with a supplied message. The HTTP transport is responsible for emitting headers/trailers, including errors without a DATA message. This helper does not implement rich status details.

`valid_method_path` accepts exact-case protobuf RPC paths with two slash-separated components, with or without a package, up to 1,024 bytes. `is_protobuf_content_type` accepts only `application/grpc` and `application/grpc+proto`; the pilot should return HTTP 415 for unsupported media types. These helpers do not route or dispatch.

## Deadlines and metadata

`timeout_ns` parses one to eight ASCII digits followed by `H`, `M`, `S`, `m`, `u` or `n`. Zero means immediately expired, omitted means the caller's configured maximum, malformed input returns `INVALID_ARGUMENT`, and large durations clamp to the caller's nanosecond cap without overflowing. It returns a relative budget. The transport must convert this to an absolute deadline and check it before/after handler execution; a synchronous handler cannot be interrupted by this helper.

`Metadata` ingests already-classified custom HTTP/2 fields, with lowercase names and ASCII or opaque binary values. It rejects reserved protocol names (including `grpc-*`, pseudo-headers, content/authority/control headers and forbidden connection fields); the transport handles those separately. It accounts each input field as name length + wire value length + 32, against remaining header budget supplied by the transport, capped at 8,192 bytes. It separately bounds the expanded logical name + decoded value + 32 total and number of entries (64), so comma-joined binary values cannot amplify retained state. Binary fields require canonical standard Base64, padded or unpadded; they are split on commas, OWS (ASCII space/tab) trimmed, and decoded in wire order, including empty values. Encoding emits unpadded Base64. Duplicate names remain separate entries. Invalid ASCII values outside printable ASCII are discarded while charging their wire cost; the transport separately rejects invalid HTTP. Invalid binary syntax or budget exhaustion leaves the whole field uncommitted. Metadata values are not automatically logged or included in errors; applications should treat credential metadata as sensitive.

## Example and verification

The [independent consumer](example/main.rt) uses explicit Protobuf wire bytes with these helpers. Build the package and separate example on the pinned Linux toolchain:

```sh
bazel test //:wire_test
cd example
bazel build //:consumer
./bazel-bin/consumer
```

The path-filtered [hosted workflow](../../.github/workflows/fang-grpc.yml) verifies native code and the independent consumer with proofs enabled. This is a pure protocol foundation for #203. No claim is made of serving a unary RPC, live deadlines/cancellation/shutdown, independent gRPC client interoperability, TLS, browser support or streaming. Those require subsequent transport integration.

[Hosted run 51199104756](https://github.com/hvckfy/Rattle-Fang/actions/runs/51199104756/job/158137300255) at `02f7a71ef12249a6e2de39204e1069ce8b825757` passed the proof-enabled native wire suite and independent consumer execution. The tests cover maximum/invalid/trailing message framing, status and HTTP/2-safe percent encoding, integer timeout units and cap, IDL path/content type, canonical padded/unpadded Base64 and atomic metadata limits. This is evidence for the exact protocol-only revision, not an actual gRPC transport test.
