# Explicit rooted HTTP routes

[Issue #123](https://github.com/hvckfy/Rattle-Fang/issues/123) covers static GET and HEAD, [#218](https://github.com/hvckfy/Rattle-Fang/issues/218) covers byte ranges and [#122](https://github.com/hvckfy/Rattle-Fang/issues/122) covers upload staging. This separate HTTP/1 module consumes [the experimental Linux adapter](../linux/README.md). Its trust assumptions and outstanding official runtime prerequisites apply. The adapter requires the Fang revision with `Status::PartialContent` and opt-in `Response::head_length`.

For immutable assets already known at build time, prefer the [embedded asset approach](../../../docs/STATIC_ASSETS_EVALUATION.md). It avoids runtime path selection, descriptor pressure, blocking reads and storage administration. Use a private publication tree for content whose lifetime is managed independently of the executable.

## Configure explicit handlers

The [complete consumer](tests/routes.rt) registers a fixed URL for each object and a separate route for each method. Its short-lived test server listens only on loopback. Apply authorization, quotas and admission in the real application before invoking the helper.

```rust
use fang::{App, Request, RequestValues};
use fang_files_http::Asset;
use fang_files_linux::Root;
use std::sync::Arc;

let root = Arc::new(Root::open("/srv/example/private").unwrap());
let mut app = App::new();
for method in [b"GET".as_slice(), b"HEAD".as_slice()] {
    let directory = root.clone();
    let asset = Asset::new(b"/public/manual.pdf", 42, 65536).unwrap();
    app.route(method, b"/public/manual.pdf", move |request: &Request, _: &mut RequestValues| {
        asset.respond(&directory, request)
    })?;
}
```

- A path has 2–256 bytes and starts with a slash. Nonempty components use ASCII letters, digits, dot, underscore and hyphen. Dot and dot-dot components are excluded. Compare the original path before the query string exactly. There is no percent decoding, filename inference or request-derived storage name. The configured URL supplies the MIME hint through Fang's `mime_type_for_name`. Unknown extensions get `application/octet-stream` and the response carries `nosniff`. Publish only trusted content under active MIME types and isolate untrusted user uploads on an appropriate origin.
- The per-response byte limit is 0–65,536 inclusive. Configure the Fang server to admit at least that many bytes. The cap applies to the selected response, so a small range may succeed on a larger object. Missing, disallowed and oversized objects map to fixed 404 responses. Read failure before returning the buffered response maps to a fixed error. Directories, paths and storage diagnostics never appear in application errors.
- Every lookup acquires one pinned version for metadata and all reads. GET buffers the selected bytes before the response is sent. HEAD opens the same version, emits the equivalent full-representation length using the explicit HEAD API and performs no data read. Ordinary return, interruption and errors release descriptors. No file descriptor is retained for socket writes. This bounded handler has no large streamed response mode.
- Assign globally unique immutable positive IDs per deployment. The strong entity tag is a quoted `object-<id>`. Never reuse a published ID for another byte sequence at the same URL, including after deletion or backup restore. Allocate a new ID and install a new mapping. This is an application-maintained version identifier. The adapter does not hash the file.

## Identity representation and range handling

Only the original, identity-coded representation is supported. Exclude these routes from compression, transcoding and any middleware that edits the payload, tag, status or length. The handler emits `Cache-Control: no-transform` and `Accept-Ranges: bytes`. It never adds a content coding. Apply earlier application preconditions before calling `respond`. A matching Fang `If-None-Match` returns 304 before range evaluation.

The [selector](../src/ranges.rt) follows the GET-only scope of [RFC 9110 section 14.2](https://www.rfc-editor.org/rfc/rfc9110.html#section-14.2). HEAD ignores Range and carries full metadata on success. A single bytes field admits an inclusive start and end, an open end or a suffix. Unknown units, multiple fields or ranges, malformed syntax and reversed bounds select the full response. Decimal overflow saturates at u64 maximum after validating all digits. A large end clips to the last byte. A large suffix covers all bytes. A start at or beyond the end, a zero suffix or a valid range on an empty object yields 416 with `Content-Range: bytes */N` and zero payload length.

A satisfiable range yields 206 with `Content-Range: bytes start-end/N` and the selected length. [If-Range](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.5) requires exactly one matching strong entity tag when present. Dates, weak tags, duplicates and mismatches select the full response. Field values above 8,192 bytes are ignored or fail that comparison. The helper's current tag is at most 256 bytes of quoted printable ASCII. Fang's own wire limits apply before the handler.

## Upload lifecycle

Register `App::route_with_reader` with finite `BodyLimits` for total wire payload and time. Share one `Uploads` budget for active drafts and an independent file byte cap. Call `stage_body` for raw content or `stage_part` for the supported multipart profile. Both use a fixed 8 KiB read buffer and return an unpublished sealed object only after complete input. Decide authorization and content policy again before calling `commit`. Drop or discard on any refusal. A collision, write or seal failure never overwrites an existing object. A client disconnect after successful publication can lose the acknowledgement. Reconcile through an application request identifier.

The streaming multipart helper deliberately accepts one strict spelling. Use a single `Content-Type: multipart/form-data; boundary=TOKEN` with 1–70 alphanumeric, hyphen or underscore bytes. The sole part has exactly `Content-Disposition: form-data; name="file"; filename="DISPLAY"` with optional following `Content-Type: application/octet-stream`. DISPLAY is 1–256 printable ASCII bytes excluding quotes and backslash. It is discarded. The server supplies the ID independently. Require CRLF, a final closing delimiter with CRLF and no epilogue. A second part or a delimiter prefix inside the payload with a malformed suffix aborts the upload. Quoted boundaries, alternate header spellings and general multipart forms are outside this profile.

The opening delimiter and part headers together have a 1,024-byte cap. The scanner holds at most one block plus a possible closing delimiter between deliveries. It checks interruption before reads and after sealing. A synchronous filesystem operation already under way can block. A short request, oversized object, malformed later part or interrupted stream drops the unnamed file. On success the staged object retains its upload permit through the publication decision.

## Hosted Linux consumer

Run in this directory on a disposable Linux x86-64 runner satisfying the [storage assumptions](../linux/README.md). The [independent Python client](tests/routes.py) starts the built listener on an assigned loopback port using fresh synthetic objects. It checks method parity, MIME, malicious or absent paths, unsuitable inodes, limits, conditional requests, range metadata, early disconnects, incomplete input, oversized uploads, multipart failure after a prefix, collision and descriptor release.

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:routes
bash ../linux/check-imports.sh bazel-bin/routes.verdict.axioms
timeout 90s python3 -I tests/routes.py
```
