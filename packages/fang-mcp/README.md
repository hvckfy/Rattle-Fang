# Optional MCP server

This checkout-only module implements a bounded stateless JSON subset of
[MCP over HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports).
See the [read-only example](../../tools/fang-dev-mcp/main.rt) and its
[separate transport client](../../tools/fang-dev-mcp/client.py).
The ordinary Fang target has no MCP dependency.

## Serve a catalog

Implement `Application` with a live principal lookup, a permission decision
per entry, and an invocation callback. Build `Server::new` once and mount
`server.post(request, &cancelled)` at a single `App::post` path. Share that
server across calls. Only return a principal for a currently valid grant.
The server rechecks the principal before release and rechecks the entry
after an invocation. Enforce authorization again at the actual side effect.
Never replay a mutation solely because a client lost the response.

The caller supplies a trusted HTTPS origin. An empty configured origin
allows clients without an Origin header only. Reject query parameters and
multiple Authorization headers. The hosting application supplies TLS, token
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
  initialization notifications have an empty 202 response. No streaming,
  batch, subscription, sampling, extension or arbitrary schema support.
- Up to 16 static entries. Plain portable ASCII names or ASCII resource
  URIs, fixed text results and at most one required string named `input`.
  Unused arguments never reach callbacks. Inputs are capped at 4,096 UTF-8
  bytes and outputs at 8,192 before JSON escaping. The application must
  bound work and allocation while producing the result. The request and
  response use the standard Fang JSON byte and depth limits.
- A server admits 1–256 concurrent requests. Excess requests receive 429.
  Timeouts up to 60 seconds and external cancellation are cooperative.
  Poll `Budget::stopped` during long work. The permit stays charged until
  return. The buffered route cannot itself observe a disconnected client.

This is an experimental profile. The native tests and HTTP fixtures check
specific cases. No interoperability certification or proof of arbitrary
application authorization is claimed.
