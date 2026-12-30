# Optional MCP server

This checkout-only module implements a bounded stateless JSON subset of
[MCP over HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http).
See the [read-only example](../../tools/fang-dev-mcp/main.rt) and its
[separate transport client](../../tools/fang-dev-mcp/client.py).
The ordinary Fang target has no MCP dependency.

## Serve a catalog

Implement `Application` with a live principal lookup, a permission decision
per entry, and an invocation callback. Build `Server::new` once and mount
`server.post(request, &cancelled)` at a single `App::post` path. Share that
server across calls. Only return a principal for a currently valid grant.
The server rechecks the principal and every disclosed entry before it returns
a response, including all descriptors in a filtered list. A changed principal
receives a fresh 401 challenge. A withdrawn grant discards the response and
returns 403. Lookup and grant callbacks may run more than once. Keep them
bounded and free of side effects. These sequential checks cannot close races
after the last observation. Enforce authorization again at the actual side effect.
Never replay a mutation solely because a client lost the response.

The caller supplies one trusted HTTPS origin using Fang's serialized origin
grammar (lowercase DNS-style host and optional canonical port, no path).
Configuration uses the existing Cors validator without mounting CORS middleware.
A present Origin must match exactly once. An empty configured origin allows
clients without an Origin header only. Query parameters and repeated
Authorization headers are rejected before principal lookup. The hosting application supplies TLS, token
verification, cancellation and credential rotation. Never put secrets in
descriptions or exception strings. The public example exposes fixed, public
data over loopback and accepts no credentials.

## Profile

- Modern clients use `server/discover` with 2026-07-28 protocol, method and
  entry headers and per-request metadata. The
  [2025-11-25 handshake](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)
  supports clients such as RattleForge's existing integration. Send the
  negotiated version on subsequent calls. No persistent sessions.
- Ping, tool, resource and prompt listing, tool calls, text resource reads
  and prompt retrieval return a single JSON response. Acknowledged legacy
  initialization notifications have an empty 202 response. Their optional
  params and metadata must be objects and cannot select a modern version.
  Malformed notification parameters receive an empty 400. No streaming,
  batch, subscription, sampling, extension or arbitrary schema support.
- Up to 16 static entries. Plain portable ASCII names or ASCII resource
  URIs, fixed text results and at most one required string named `input`.
  Resource keys require a scheme, `://` and a nonempty suffix with complete
  percent escapes. The server compares keys literally. It does not resolve
  URIs or validate scheme-specific rules.
  Unused arguments never reach callbacks. Inputs are capped at 4,096 UTF-8
  bytes and outputs at 8,192 before JSON escaping. The application must
  bound work and allocation while producing the result. The request and
  response use the standard Fang JSON byte and depth limits.
- A server admits 1–256 concurrent requests. Excess requests receive 429.
  Timeouts up to 60 seconds and external cancellation are cooperative.
  Poll `Budget::stopped` during long work. It also checks Fang's request
  interruption signal and fails closed on clock errors. Socket hangup
  detection depends on the hosting transport. A one-way FIN alone is
  insufficient. A blocking callback cannot be forcibly interrupted. The permit
  stays charged until return, even after cancellation. A late result is
  discarded and receives 503 if the connection still permits a response.

This is an experimental profile. The native tests and HTTP fixtures check
specific cases. No interoperability certification or proof of arbitrary
application authorization is claimed.

## Refusals and Linux fixtures

The profile accepts one application/json document of at most 65,536 encoded
bytes and 32 container levels. Fang field lookups inspect at most 32 members
per accessed object. Request IDs are string tokens or signed i64 integers,
with at most 512 encoded bytes including string quotes. The tool schema's
character count is an upper bound. The server independently checks decoded
UTF-8 byte length. It forwards only the declared input to the callback.

- Unsupported request media type returns 415. Malformed JSON returns 400 with
  `-32700`. Invalid envelopes and ambiguous ID or method fields produce a
  fixed `-32600` error with a null ID. JSON replies carry `Cache-Control: no-store`.
- Invalid client metadata or malformed call arguments return `-32602`.
  Denied and unknown entries share the same response and never run a callback.
- Tool errors and oversized tool output produce fixed `isError` content.
  Resource and prompt execution failures produce `-32603`. Exception details
  and application output are omitted on failure.

The [native route scenarios](src/tests.rt) exercise synthetic principals,
list and call authorization, cancellation during a blocked callback,
concurrent excess admission, a real elapsed deadline, recovery of permits
and payload boundaries. The [loopback client](../../tools/fang-dev-mcp/client.py)
checks actual HTTP headers, JSON-RPC errors, IDs and encoded input boundaries.
Use the pinned Linux toolchain from the respective module directories.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:mcp_test
cd ../../tools/fang-dev-mcp
bazel build --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:dev_mcp
timeout 90s python3 -I client.py ./bazel-bin/dev_mcp
```
