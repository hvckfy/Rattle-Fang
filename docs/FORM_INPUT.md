# URL-encoded form input

**Status: Planned.** Fang does not currently decode URL-encoded request bodies. This note records a candidate contract for FANG-025; it does not describe an available API.

The planned decoder operates on `Request::body()`, after the HTTP exchange has validated and removed fixed-length or chunked transfer framing. It does not change routing, query parsing, or transport framing. `Request::query_pairs()` reads only the request target and is not a form-body decoder.

## Proposed contract

- Accept exactly one `Content-Type` field whose media type is `application/x-www-form-urlencoded`, case-insensitively. A single `; charset=utf-8` parameter may be accepted. Missing, repeated, malformed, or unsupported content types return a fixed media-type error.
- The encoded body is bounded by the request-body limit already enforced by the server. An HTTP body that exceeds that transport limit is rejected by the exchange (413); it does not reach the decoder.
- Split the encoded body on `&`, ignore empty segments, and split each non-empty segment at its first `=`. Preserve pair order and duplicate keys. A segment without `=` has an empty value; `key=` also has an empty value. Reject an empty key, including a segment beginning with `=`.
- Decode `+` as a space and valid `%HH` escapes as one byte in a single pass. Reject an incomplete or non-hex escape. Do not recursively decode bytes produced by an escape. Return byte strings so UTF-8 validation remains an explicit application choice.
- Limit the number of decoded pairs to 32, matching the existing query parser's current bound. If a body exceeds the pair limit or contains malformed encoding, return one fixed error and no partial result.

These are proposed semantics, not compatibility guarantees. Before implementation, confirm the content-type parameter policy and pair limit against intended callers. In particular, do not infer that query parsing and form parsing must share every rule merely because both use percent escapes.

## Planned regression cases

| Input or condition | Expected behavior |
| --- | --- |
| Missing `Content-Type` | Fixed media-type error |
| Repeated `Content-Type` fields | Fixed media-type error |
| Wrong or unsupported media type | Fixed media-type error |
| Ordered duplicate keys, `+`, `%HH`, and a value containing `=` | Preserve order and duplicates; decode once |
| Empty segments, a key without `=`, or an empty value | Apply the documented pair rules above |
| An empty key, including `=value` | Fixed decode error; no partial result |
| Incomplete or non-hex percent escape | Fixed decode error; no partial result |
| Exactly 32 pairs and then 33 pairs | Accept the boundary; reject the excess |
| Body at and above the configured request-body limit | Decode the in-limit body; reject excess at the transport layer |
| Equivalent fixed-length and chunked bodies | Produce the same decoded pairs |
| A following request on a reused connection | Preserve its framing and body unchanged |

This scope excludes multipart input, file writes, upload cleanup, and streaming. It also does not promise a response or a particular error status for application-level decoding errors; callers remain responsible for mapping those errors.
