# Fang Redis-compatible client

This independent experimental Rattle module implements bounded RESP2 framing for Redis and Valkey. It has no Fang core dependency and does not change framework defaults. Its own version is 0.1.0 and it uses the official Rattle prebuilt compiler at `3237c1496bb7566637d2bacf51c67d8c984d4e56` with Bazel 9.3.1. It is not a published registry package.

The codec accepts RESP2 simple strings, error lines, signed integers, binary bulk strings, arrays, null bulk strings and null arrays. Limits: 1 MiB per frame (including framing), 1,000,000 bytes per bulk value, 1,024 bytes per line, 1,024 total values per frame and 16 nested array levels. It rejects trailing bytes and unsupported reply kinds. Error text is discarded rather than logged, and command arguments are encoded as length-prefixed bulk strings. No TLS or network client is claimed at this stage.

Protocol references: [Redis RESP specification](https://redis.io/docs/latest/develop/reference/protocol-spec/) and [Valkey RESP specification](https://valkey.io/topics/protocol/). No driver implementation is reused.

## Verification

The hosted package workflow builds and tests the codec using the pinned proof-enabled Rattle configuration. Rust dialect checks memory safety; they do not prove the full wire protocol or absence of allocation failure. The project is experimental and unaudited.
