# Fang Redis-compatible client

An experimental, independently versioned optional client module for Redis or Valkey. The client can be used without Fang; the root framework has no dependency on it. It is not a published registry package.

- Version: 0.1.0.
- Rattle: official prebuilt compiler at `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1.
- The package uses only the pinned standard library. It does not import a Fang API and targets the same toolchain as Fang 0.1.0. There are no foreign calls or external driver dependencies.

A consumer adds `bazel_dep(name = "fang_redis", version = "0.1.0")` and a local path override to this package's checkout. It must also pin Rattle at the commit above, select the official prebuilt compiler and build with proofs enabled. Use `@fang_redis//:fang_redis` as a dependency in its Rattle build rule. No registry installation or production readiness is claimed.

## Blocking application API

Create a `Config` from a numeric loopback socket address and an operation timeout in (0, 60 seconds]. Use `Config::with_credentials(Credentials::new(user, password)?)` for ACL authentication or `Credentials::password` for the default user. Credentials are byte strings of at most 1,024 bytes each. No credentials or raw server-error message are formatted by the driver.

The `Client::connect(&config)` call establishes a TCP connection, optionally authenticates and requires explicit `HELLO 2` protocol confirmation. The client supports RESP2 only; RESP3 is not silently selected or accepted. A single client exclusively owns its socket. `execute(Command::Get(key))` returns the typed `Reply` value, e.g. a null or non-null bulk string. Commands support ping, get/set/set with expiry, delete, exists, increment, hash get/set/delete/get-all, expiry, TTL and persist. Command arguments are binary-safe and length-prefixed. The raw `encode_command` codec is separate from network execution; the client restricts its commands to one-reply RESP2 operations. Pub/sub, transaction mode, cluster redirects, database selection, scripts and arbitrary administrative commands are not supported.

Use `Pool::new(config, capacity)` with a capacity of 1–16 and `pool.acquire()` for shared application state. Its returned lease can execute or pipeline commands; dropping a lease returns healthy sockets or releases the slot. An exhausted pool returns `Error::PoolExhausted` rather than waiting behind another handler. The pool does not hold a lock across network I/O. Failed/explicitly discarded sockets are not returned. New acquisition may establish a replacement socket; no command is ever silently retried. Call `pool.close()` to reject new acquisitions and close idle sockets. Existing leases can complete and close when returned.

A Fang handler can own an application-held pool and acquire a lease before a synchronous cache operation. Map pool exhaustion/unavailable transport to an application service-unavailable policy without exposing data or error details. A Redis miss is a null bulk reply, not transport failure. This API occupies a worker while it waits: it is not async, and an arbitrary Fang handler is not automatically cancellable. Integration test code lives in [tests/backend.rt](tests/backend.rt), using a hosted test service and a single-slot pool. The separate [Fang cache consumer](examples/consumer/cache_example.rt) owns a pool in a captured route handler and checks the observable HTTP response against the backend. Its [module](examples/consumer/MODULE.bazel) pins Fang and Fang Redis separately and uses local checkout overrides in CI. The driver itself still has no Fang dependency.

## Pool accounting

The [pool](src/pool.rt) keeps the idle connections and two counts under one mutex. The [slot contracts](src/slots.rt) define the live count as the idle list length plus outstanding leases plus pending dials. Their sum stays within the configured capacity. There is no separate live counter.

- Acquisition takes the last idle connection, reserves a dial if there is room, or reports exhaustion. A closed pool refuses acquisition.
- A dial runs outside the mutex. Its completion releases the reservation and grants a lease only if the connection succeeded and the pool is still open. A failed dial keeps its original error. A successful dial that finds the pool closed returns `Error::Closed`.
- A lease holds its slot until drop, even after a transport fault or `discard()`. Return appends the connection to the idle list only if both the client and pool are open.
- Close marks the pool closed and takes the entire idle list. Later closes take an empty list. A lease granted under the mutex before close can reach its caller after close and still finish its work.

These are logical slots. A retired transport can still await destruction outside the mutex. The contracts cover the state transitions, assuming normal locking, one completion per reservation, one return per dropped lease and an accurate `is_open()` result from the [client](src/client.rt). They do not establish socket liveness, scheduling, connector correctness or recovery from process abort.

## RESP2 wire grammar

The [decoder](src/resp.rt) consumes one reply at a time. Each successful slice read takes the exact requested prefix and leaves the suffix for the next read. Streaming reads report the frame's wire byte count. A transport can read ahead into its own buffer. Public `decode` rejects a nonempty suffix. After any failure the caller abandons the decoder. The source can have consumed part of a field.

| Marker | Accepted value |
| --- | --- |
| `+` or `-` | Up to 1,024 bytes other than CR and LF, then CRLF. A simple reply retains those bytes. A server error discards them and returns only `ServerError`. |
| `:` | Optional `+` or `-`, then at least one ASCII digit, then CRLF. Leading zeros are accepted. The magnitude limit is 2⁶³ for negative numbers and 2⁶³ − 1 otherwise. |
| `$` | Decimal length and CRLF followed by that many arbitrary bytes and CRLF. The payload may include NUL, CRLF and frame markers. The special length `-1` ends at the first CRLF and denotes a null bulk. |
| `*` | Decimal child count and CRLF followed by exactly that many replies in order. The special count `-1` denotes a null array. |

The 1,024-byte line limit also applies to integers, lengths and counts. Only the exact two bytes `-1` denote null. Other lengths and counts require one or more unsigned ASCII digits. Zero denotes an empty bulk or array. The [decimal fold](src/decimal.rt) checks each digit and rejects the first malformed or excessive prefix. Invalid integers return `Protocol`. An excessive length or count returns `Limit`.

The [frame budget](src/framing.rt) counts every requested byte including delimiters. A bulk allocation requires room for its declared size and the final CRLF within the remaining allowance. The source may still be truncated. Each node, including the root and each null or empty value, spends one of 1,024 slots. Every array spends a nesting level, even a null or empty one. A scalar can occur under 16 arrays. An unfinished parent accepts one completed child at a time and can finish only at its declared count.

The [command encoder](src/command.rt) writes one array containing 1–16 bulk arguments. The command name must be nonempty. Decimal counts use the pinned standard library's unsigned formatting. The [argument fold](specs/Lib.antt) specifies the exact bytes appended to an existing pipeline on success. Invalid command shape takes precedence over size errors. For valid commands the error contract requires an argument larger than 1,000,000 bytes or an encoding larger than 1 MiB including any earlier commands. A failed private append may leave earlier bytes in the buffer. On encoding failure the public encoder discards its private buffer. The [client](src/client.rt) discards the entire pending pipeline without sending any of it.

### Finite input and partial reads

The [finite-input grammar](specs/Lib.antt) tracks the unread bytes and the remaining allowances for bytes and nodes. The [line invariant](proofs/Invariants.antt) relates the original scan to the unconsumed input and the line built so far. The array invariant relates each pending parent to its completed children in order and a parser for the remaining count. Each child inherits both allowances. The recursive contract counts the returned nodes and array levels and requires at least three wire bytes per node.

For a slice, the [reader](src/resp.rt) specifies the exact value, byte count and untouched suffix on success. On failure it specifies the error and the exact suffix after the consumed prefix. An exhausted allowance takes precedence over missing bytes. A short slice read consumes none of that read. Earlier reads remain consumed. For example, given `b"$1\r\nX\r"` and seven bytes of allowance, the decoder consumes the header and X. The final two-byte read fails and leaves the lone CR. A line ending in a lone CR consumes that CR before it attempts to read LF. Public `decode` checks the total input cap first and rejects any bytes following a complete reply.

Only `SliceSource` opts into the finite-input contract. A socket can buffer later bytes or disconnect while filling one request. An I/O error can consume part of the failed read. There is no rollback or connection reuse guarantee. The compiler, standard library, allocation and transport remain trusted.

## Bounds and failures

- A single reply uses at most 1 MiB of wire bytes (including framing), with 1,000,000 bytes per bulk value, 1,024 bytes per line, 1,024 total values and 16 nested array levels. The parser rejects malformed, truncated, unsupported or oversized frames. The public `decode` function also rejects trailing bytes.
- A pipeline contains at most 32 commands, at most 1 MiB of outgoing encoded bytes and at most 4 MiB of total reply frame bytes, with the single-reply bounds applying independently. Returns replies in request order, including redacted `Reply::ServerError` slots. A regular `execute` maps server error to `Error::Server`.
- One connect/auth/hello deadline and one deadline per execute/pipeline cover all socket reads and writes. The driver uses a bounded 8 KiB read-ahead buffer and adjusts socket timeouts to remain within the operation's monotonic clock budget; scheduler/kernel timing can overrun a deadline. An application cannot preempt arbitrary driver blocking before that deadline. Incoming allocations are bounded by byte/item limits, not a hard process RSS ceiling.
- On protocol error, timeout, malformed/oversized reply or transport failure the socket becomes unusable and closes. No partial pipeline result is returned. A write may have reached the server even when the response is unavailable; never automatically retry non-idempotent operations.
- A complete server error does not poison the connection; invalid local input is rejected before sending. Pool reuse does not prove a remote socket is still alive: a later command may fail, and the next lease can reconnect. No command execution is repeated automatically.

## Network and trust

Plain TCP is restricted to numeric loopback addresses. The module also exposes a generic `Connection` and `ConnectionPool` over `Transport` and `Connector` traits. A separate transport must enforce the remaining connect/read/write timeout, manage its own socket lifecycle and establish peer trust before returning to the driver. This extension point does not authenticate a peer by itself. Native TLS is not implemented by this default module: the pinned standard library supplies TCP and timeouts but not an authenticated TLS transport. A separately managed local proxy can forward to a remote TLS endpoint only if it verifies the remote server identity, trust chain and certificate validity, refuses insecure fallback, and confines the local cleartext listener to a trusted host/process boundary. The proxy is not bundled, configured or verified by this driver. Do not send credentials to an untrusted listener; a loopback address is not proof of peer identity. Do not expose Redis/Valkey directly to the Internet. This package does not implement mutual TLS, failover, credential zeroization or automatic retries.

Protocol sources: [Redis RESP specification](https://redis.io/docs/latest/develop/reference/protocol-spec/), [Valkey RESP specification](https://valkey.io/topics/protocol/), [Redis HELLO](https://redis.io/docs/latest/commands/hello/), and [Valkey HELLO](https://valkey.io/commands/hello/). No existing driver implementation is reused.

## Hosted verification

Hosted verification of the finite-input correspondence is pending. The [codec controls](tests/check_resp_proofs.py) require one equivalent change to build and targeted defects to fail at the intended method. The separate pool controls omit only the slot parametricity proof for the missing-proof case, retaining the codec loop invariants.

At `e9e811b79027f3559964f3cd95acb8f222c96711`, [attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/51478702332/attempts/1) ran on GitHub-hosted Ubuntu 24.04 with Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1. The [protocol job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51478702332/job/159085676030) checked `//:fang_redis` and passed `//:resp_test` and `//:fault_integration`. Both equivalent guards built. All 36 codec defects failed in the intended methods, including a false byte count, a missing empty-tail check, a rejection at the exact bulk cap and a spurious limit error on a valid command. The pool controls rejected all eight defects and a missing parametricity proof.

The [Redis 7.2.17](https://github.com/hvckfy/Rattle-Fang/actions/runs/51478702332/job/159085676646) and [Valkey 8.0.14](https://github.com/hvckfy/Rattle-Fang/actions/runs/51478702332/job/159085675523) jobs passed the backend and cache consumer. The [TLS matrix](https://github.com/hvckfy/Rattle-Fang/actions/runs/51478702246/attempts/1) passed both providers on each backend. Each TLS verdict depends on ten foreign assumptions. The [mixed consumers](https://github.com/hvckfy/Rattle-Fang/actions/runs/51478702272/attempts/1) passed in both modes with 18 foreign assumptions each.

The independent workflow builds with the exact compiler pin and default proof-enabled configuration. It runs codec tests, loopback malformed/fragmented/timeout fault tests, and separate Redis 7.2.17 and Valkey 8.0.14 integration jobs using architecture-specific image digests. The backend tests include password rejection, binary round-trips, hash and expiration behavior, pipeline ordering, pool exhaustion, disconnect and new acquisition. The root framework's own workflows do not rely on either backend.

The plain Rattle slot module uses [a list lemma and proof tactics](proofs/Lib.antt) and [a parametricity proof](proofs/Invariants.antt). These files refer to the library's generated goals. The [two integration binaries](BUILD.bazel) have no authored proof files of their own. They depend on the checked library and retain the default verdict checks.

The [workflow](../../.github/workflows/fang-redis.yml) checks [deliberate defects](tests/check_pool_proofs.py) in temporary copies on pull requests changing the pool and on manual runs. It also requires the library to reject a missing parametricity proof. The [fault fixture](tests/faults.rt) holds the second handshake open during close and checks replacement and reuse after failures. See the [evidence matrix](../../docs/GUARANTEES.md) for the scope of hosted checks.

At `f112e780f2e64fe8ee27834c9303901ec959fd90`, [run 51426146520, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/51426146520/attempts/1) checked `//:fang_redis` and passed `//:resp_test` and `//:fault_integration`. The equivalent guard passed. All eight defective implementations failed in the intended slot methods, and removing the invariant proof failed on `slots-Slots-is_parametric`. Both `//:backend_integration` and the consumer's `//:cache_example` passed with Redis 7.2.17 and Valkey 8.0.14.

The Rust dialect's proof checking addresses language memory safety rather than establishing a functional theorem for the protocol or absence of allocation/panic/clock failures. The tests exercise wire boundaries but do not constitute an independent security audit. Direct authenticated TLS is provided by the independent [Fang Redis TLS adapter](tls/README.md), not by this native module. The security-fixed adapter passed real Redis 7.2.17 and Valkey 8.0.14 TLS integration in [run 51143362959](https://github.com/hvckfy/Rattle-Fang/actions/runs/51143362959) on exact `a01870e`; broader protocol versions remain outside this implementation.
