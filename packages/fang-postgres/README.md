# Fang PostgreSQL package

An optional independently versioned PostgreSQL protocol 3.0 client. The package does not depend on Fang core or add any backend dependency to it. An application can own a connection independently of its HTTP framework. This **experimental development slice** is not a production database driver.

## Current transport and limitations

The only built-in transport in this independent module is explicitly named `Connection::connect_loopback_trust`. It connects solely to 127.0.0.1, accepts only the server's AuthenticationOk response, and never handles a password. Use only a disposable local trust-authenticated server such as the hosted CI fixture. It refuses password authentication instead of silently downgrading. Do not configure production PostgreSQL for trust authentication to use this package.

The client executes a single extended-query statement with typed binary parameters, including typed NULL. Result fields recognize Boolean, int4, int8, text/varchar and bytea; unrecognized binary types remain raw bytes annotated by the column OID. Applications supply trusted SQL text and never interpolate untrusted values into it. Provide each value separately using PostgreSQL placeholders.

Transactions expose explicit begin, commit and rollback methods. ReadyForQuery reports whether the session is idle, active or failed. A SQL error retains only its SQLSTATE; a synchronized session can still be used. Invalid wire messages, limits, timeout or transport failure drop the socket. There is no automatic statement retry or reconnection; timeout or a disconnect can leave the database outcome unknown. Closing the socket is not a server-side cancellation guarantee. A bounded lazy `Pool` admits up to 32 simultaneous sessions or connection attempts. `checkout` waits on a condition variable under a monotonic deadline; it never holds the mutex during network I/O. A lease is exclusive and offers the same query and transaction operations without exposing the underlying socket or session ownership. Explicit `Lease::release` returns only an idle session after `DISCARD ALL` succeeds; an unreleased lease closes its socket without performing a blocking query. Active or failed sessions and reset failures are discarded. No statement is retried. A `Session<T>` accepts an independently established transport and explicit authentication state machine; these are trusted extension boundaries, not a way to silently enable plaintext remote connections. `SessionPool<T>` accepts a caller-owned connector for that transport. No pipelining, COPY, notifications or remote plaintext connection is supported. The independent [secure PostgreSQL adapter](../fang-postgres-secure/README.md) provides authenticated TLS and SCRAM-SHA-256; it does not change this native loopback-only transport. [#261](https://github.com/hvckfy/Rattle-Fang/issues/261) is complete for its scoped driver acceptance.

## Session synchronization

Startup accepts AuthenticationOk only when its body is exactly four zero bytes and the authenticator reports completion. ParameterStatus and the optional eight-byte BackendKeyData require authentication. A second key fails. The session starts only at an idle ReadyForQuery. The caller still owns security policy and mechanism-specific stage checks.

The [driver](src/connection.rt) builds one request before taking the transport. Rejected local inputs leave the previous status and stream intact. Once sent, a normal response needs ParseComplete, BindComplete, a portal description and completion. Only RowDescription admits rows, even when it describes zero columns. Only NoData permits an empty query response. Notices and parameter updates are checked without advancing the statement. A nonfatal ErrorResponse discards the result and waits for synchronization. This can happen even after CommandComplete when a deferred constraint fails at [Sync](https://www.postgresql.org/docs/17/protocol-flow.html#PROTOCOL-FLOW-EXT-QUERY).

Only a complete ReadyForQuery with exactly one byte (`I`, `T` or `E`) permits reuse and delivery of a query SQLSTATE. A repeated error, an unexpected response after an error, or an invalid ReadyForQuery closes the session. An [ErrorResponse](https://www.postgresql.org/docs/17/protocol-error-fields.html) must include a severity (S), a five-byte SQLSTATE (C) and a nonempty UTF-8 message (M). Each field may appear only once. S must be nonempty UTF-8. With the untranslated V present, the driver classifies by V and accepts translated S. It rejects a known English severity that contradicts V, a notice level in either field, and any V outside `ERROR`, `FATAL` and `PANIC`. Without V the same three literals are the only supported S values. Only `ERROR` permits recovery. Diagnostic text is discarded. A well-formed startup error can report a SQLSTATE but never returns a session.

The [phase contracts](src/protocol.rt) check the [ordinary response table](specs/Lib.antt), startup actions, the exact severity decision, error transition, terminal outcome, and restoration of the supplied stream and status into an empty slot. [Accounting](src/accounting.rt) checks positive progress within the offered suffix, the frame and message charges, row admission and the exact remaining duration. For nondecreasing readings from one monotonic origin the remaining budget cannot increase. Interrupted calls retain the cursor. Zero counts fail with `Io`, excess counts with `Protocol`. A final time check catches late successful calls.

The [evidence matrix](../../docs/GUARANTEES.md) separates these contracts from the peer and backend checks. The driver must dispatch the actual tags and validated fields, pass the measured elapsed time from the same clock and send each request once. The transport must honor buffer and count semantics and return control. A timeout cannot interrupt arbitrary code or guarantee server cancellation.

## Pool accounting and reset

The [mutex-protected state](src/slots.rt) holds the idle sessions. Its live count is the length of that list plus leases plus outstanding connection attempts. A checkout either takes the last idle session, reserves one of the 1–32 slots or waits. The same checkout deadline covers every wait, connection startup and the decision to grant the lease. The configured operation timeout can shorten the connector budget. The pool does not hold the mutex across connector calls or queries.

Each explicit release has one operation deadline covering reset I/O and return to the pool. Only a synchronized idle session can start reset. The [extended-query exchange](src/connection.rt) must complete with NoData, the exact [`DISCARD ALL` command tag](https://github.com/postgres/postgres/blob/REL_17_6/src/include/tcop/cmdtaglist.h#L132) and idle ReadyForQuery. An empty query response, a different command or even a zero-column row description is insufficient. Failed, late or invalid sessions close before their slot is freed. Drop sends no SQL. A lock failure fails closed. A deadline prevents late publication but cannot preempt a blocking connector, destructor or mutex acquisition.

Each reservation or lease carries a private, noncopyable permit. The [contracts and evidence](../../docs/GUARANTEES.md) cover the joint permit and slot transitions. A successful publication, refund, recycle or retirement disables its input permit. A second use leaves the counts unchanged, even if another owner still holds a slot. The Rust-dialect [wrapper](src/pool.rt) must supply the actual session state and deadline observations, return the matching permit to the same pool on every ordinary exit, and run normal destructors. The connector and authenticator are trusted to establish the session. No claim covers panic unwinding, physical socket lifetime, fairness, exact scheduling or the database's handling of a reset.

## Using a pool in Fang

The [independent Fang application consumer](tests/fang-consumer/app_example.rt) builds the two separate modules and captures an owned pool in a handler. The handler checks out a session, uses a request-path capture as a typed Bind parameter, returns only a fixed application error if the database fails, and releases/reset the session. It is exercised against the disposable backend by the hosted workflow. A real application must use a reviewed authenticated transport rather than the test-only trust constructor.

## Limits

| Resource | Bound |
| --- | ---: |
| Incoming frame length, including its length word | 1 MiB |
| Admitted startup frames | 64 messages within 1 MiB |
| Admitted query frames | 1,152 messages within 4 MiB |
| Result rows | 1024 |
| Columns and parameters | 128 |
| SQL bytes | 64 KiB |
| Startup identity string | 63 bytes |
| Operation and checkout timeouts | greater than zero, at most 60 s |
| Pool slots | 1–32 |

The deadline covers all partial I/O in one operation. Message admission precedes the header read. Each admitted frame is charged for its tag, length word and body before allocating the body. Rejecting a frame can cost one more five-byte header. The byte cap does not bound allocator overhead. Execute requests 1,025 rows so the client can detect a result larger than 1,024 rows.

## Build and verification

This module declares version 0.1.0 independently of Fang. The hosted workflow uses the official prebuilt Rattle compiler at `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1, and standard Ubuntu 24.04. It validates protocol boundaries, exercises [malformed peers and deadlines](tests/peer.rt), and runs the [executable integration](tests/backend.rt) against disposable PostgreSQL 17.6 services on loopback, with the workflow pinning the observed image digest. The earlier pool results below cover a separate revision. Wider server compatibility and production readiness remain unverified.

At `906a3b28fe6330e66318fe5b3cf2025b838dbf67`, [attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/51485281851/attempts/1) checked `//:fang_postgres` and passed `//:protocol_test`. The [native job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51485281851/job/159107480320) accepted equivalent guards and rejected all 38 [session defects](tests/check_session_proofs.py) at their intended methods, all 14 pool defects and a missing invariant proof. The peer and backend binaries retained their verdicts. The peer checked localized errors, conflicts, invalid fields, truncation and late I/O. The server fixture returned SQLSTATE 23505 at Sync, reached idle and accepted the next query. The independent application and core build passed. The [secure adapter](https://github.com/hvckfy/Rattle-Fang/actions/runs/51485281748/attempts/1) passed with both OpenSSL providers under its existing foreign contracts.

At `a1d5cf6d176d3a1dc23d1e68b7e315f3ca6f7cf1`, the [PostgreSQL job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51462503339/job/159031110796) in [attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/51462503339/attempts/1) checked `//:fang_postgres` and passed `//:protocol_test`. Both integration binaries retained their verdict actions. The [negative controls](tests/check_pool_proofs.py) accepted an equivalent guard and rejected fourteen defects and a missing parametricity proof. The peer, real PostgreSQL 17.6 backend and independent `//:app_example` ran successfully. The [secure adapter](https://github.com/hvckfy/Rattle-Fang/actions/runs/51462503484/attempts/1) passed with both OpenSSL providers under the existing foreign-function assumptions.

The Rattle Rust dialect uses bounds checks and the proof-enabled build checks its memory-safety obligations, not a handwritten functional correctness theorem for PostgreSQL, server semantics, absence of every runtime panic, side-channel guarantees or production security. There is no foreign cryptographic dependency in this slice.

Protocol definitions come from the official [message formats](https://www.postgresql.org/docs/17/protocol-message-formats.html) and [message flow](https://www.postgresql.org/docs/17/protocol-flow.html).

The package is part of the repository's [Apache-2.0 licensed source](../../LICENSE).
