# In-memory attachment responses

`Response::attachment` returns an owned byte buffer as an in-memory HTTP 200 attachment. This recipe uses [tests/consumer/attachment_example.rt](../tests/consumer/attachment_example.rt) as its reference source.

## Basic recipe

Pass an advisory filename and an owned payload buffer to `Response::attachment`:

```rust
use fang::{ApplicationError, Request, RequestValues, Response};

fn download(_: &Request, _: &mut RequestValues) -> Result<Response, ApplicationError> {
    Response::attachment(b"Example_1-2.bin", b"\x00\xff\n".to_vec())
}
```

## Response headers

A successful `Response::attachment` call generates a 200 response with the following headers:

- `Content-Type: application/octet-stream`
- `Content-Disposition: attachment; filename="<filename>"`
- `Content-Length: <payload.len()>` (omitted for `HEAD` requests)

For example, a `GET /download` request produces:

```http
HTTP/1.1 200 OK
Connection: close
Content-Type: application/octet-stream
Content-Disposition: attachment; filename="Example_1-2.bin"
Content-Length: 3

\x00\xff\n
```

`HEAD` requests retain the `Content-Type` and `Content-Disposition` headers but omit the response body and the `Content-Length` header.

## Filename and payload bounds

- **Filename grammar**: Must be 1–128 ASCII bytes, start with an alphanumeric byte (`a-z`, `A-Z`, `0-9`), and contain only ASCII alphanumeric characters, `.`, `_`, or `-`.
- **Constructor payload size**: Accepts 0–67,108,864 bytes (64 MiB). This is an upper bound on the owned response draft, not a promise that a configured server will send it.
- **Invalid input error**: An invalid filename or oversized body returns `ApplicationError::Internal` (with the default error policy, a fixed 500 response).
- **Server response cap**: `ServerConfig.response_body_limit` defaults to 65,536 bytes (64 KiB), configurable from 1 byte to 64 MiB. If the body exceeds the configured limit, the server discards the response (including attachment headers) and sends the fixed 500 response instead, without invoking the error policy. See the [response and server limits](DESIGN.md#in-memory-attachments).

## Advisory filename vs. filesystem paths

The filename passed to `Response::attachment` is strictly an advisory header label for the browser or HTTP client. It does not resolve filesystem paths, open files from disk, inspect directory trees, or validate path safety. Callers requiring disk-backed static file serving must manage file I/O separately.
