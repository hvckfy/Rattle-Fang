# URL-encoded form input

**Status: Implemented, unstable API.** `Request::form_pairs()` decodes bounded URL-encoded request bodies. See the [executable form example](../tests/consumer/form_example.rt), [getting-started guide](GETTING_STARTED.md#read-and-write-metadata) and [design contract](DESIGN.md#routing-and-handlers-implemented-api-not-stable). Filesystem uploads and cleanup remain separate work.

The decoder operates on `Request::body()`, after the HTTP exchange has validated and removed fixed-length or chunked transfer framing. It does not change routing, query parsing, or transport framing. `Request::query_pairs()` reads only the request target and is not a form-body decoder.

## Implemented contract

- Accept exactly one `Content-Type` field whose media type is `application/x-www-form-urlencoded`, case-insensitively. A single literal suffix `; charset=utf-8` is accepted. Missing, repeated, malformed, or unsupported content types return the same `RequestError` (`invalid form`).
- The encoded body is bounded by the request-body limit already enforced by the server. An HTTP body that exceeds that transport limit is rejected by the exchange (413); it does not reach the decoder.
- Split the encoded body on `&`, ignore empty segments, and split each non-empty segment at its first `=`. Preserve pair order and duplicate keys. A segment without `=` has an empty value; `key=` also has an empty value. Reject an empty key, including a segment beginning with `=`.
- Decode `+` as a space and valid `%HH` escapes as one byte in a single pass. Reject an incomplete or non-hex escape and decoded C0 or DEL bytes. Do not recursively decode bytes produced by an escape. Return byte strings so UTF-8 validation remains an explicit application choice.
- Limit the number of decoded pairs to 32, matching the existing query parser's current bound. If a body exceeds the pair limit or contains malformed encoding, return one fixed error and no partial result.

These are the current bounded semantics, not a stable compatibility guarantee. The helper shares byte-pair decoding with query parsing but reads the body and checks its own media type. It returns an error rather than writing a response.

## Boundary behavior

| Input or condition | Expected behavior |
| --- | --- |
| Missing `Content-Type` | `invalid form` |
| Repeated `Content-Type` fields | `invalid form` |
| Wrong or unsupported media type | `invalid form` |
| Ordered duplicate keys, `+`, `%HH`, and a value containing `=` | Preserve order and duplicates; decode once |
| Empty segments, a key without `=`, or an empty value | Apply the documented pair rules above |
| An empty key, including `=value` | `invalid form`; no partial result |
| Incomplete or non-hex percent escape | `invalid form`; no partial result |
| Exactly 32 pairs and then 33 pairs | Accept the boundary; reject the excess |
| Body at and above the configured request-body limit | Decode the in-limit body; reject excess at the transport layer |
| Equivalent fixed-length and chunked bodies | Produce the same decoded pairs |
| A following request on a reused connection | Preserve its framing and body unchanged |

For outbound component encoding, the separately versioned optional HTTP client exposes [a bounded pure query-pair encoder](../packages/fang-http-client/README.md#encode-decoded-query-pairs) with finite synthetic round-trip fixtures against this decoder. The core input API does not depend on that encoder.

This helper excludes multipart input (use `Request::multipart()` with explicit limits), file writes, upload cleanup, and streaming. It also does not promise a response or a particular error status for application-level decoding errors; callers remain responsible for mapping those errors.
