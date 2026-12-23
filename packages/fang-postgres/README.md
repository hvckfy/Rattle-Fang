# Fang PostgreSQL package

An optional independently versioned PostgreSQL protocol 3.0 client. The package does not depend on Fang core or add any backend dependency to it. An application can own a connection independently of its HTTP framework. This **experimental development slice** is not a production database driver.

## Current transport and limitations

The only built-in transport in this independent module is explicitly named `Connection::connect_loopback_trust`. It connects solely to 127.0.0.1, accepts only the server's AuthenticationOk response, and never handles a password. Use only a disposable local trust-authenticated server such as the hosted CI fixture. It refuses password authentication instead of silently downgrading. Do not configure production PostgreSQL for trust authentication to use this package.

The client executes a single extended-query statement with typed binary parameters, including typed NULL. Result fields recognize Boolean, int4, int8, text/varchar and bytea; unrecognized binary types remain raw bytes annotated by the column OID. Applications supply trusted SQL text and never interpolate untrusted values into it. Provide each value separately using PostgreSQL placeholders.

Transactions expose explicit begin, commit and rollback methods. ReadyForQuery reports whether the session is idle, active or failed. A SQL error retains only its SQLSTATE; a synchronized session can still be used. Invalid wire messages, limits, timeout or transport failure drop the socket. There is no automatic statement retry or reconnection; timeout or a disconnect can leave the database outcome unknown. Closing the socket is not a server-side cancellation guarantee. A bounded lazy `Pool` admits up to 32 simultaneous sessions or connection attempts. `checkout` waits on a condition variable under a monotonic deadline; it never holds the mutex during network I/O. A lease is exclusive and offers the same query and transaction operations without exposing the underlying socket or session ownership. Explicit `Lease::release` returns only an idle session after `DISCARD ALL` succeeds; an unreleased lease closes its socket without performing a blocking query. Active or failed sessions and reset failures are discarded. No statement is retried. A `Session<T>` accepts an independently established transport and explicit authentication state machine; these are trusted extension boundaries, not a way to silently enable plaintext remote connections. `SessionPool<T>` accepts a caller-owned connector for that transport. No pipelining, COPY, notifications or remote plaintext connection is supported. The independent [secure PostgreSQL adapter](../fang-postgres-secure/README.md) provides authenticated TLS and SCRAM-SHA-256; it does not change this native loopback-only transport. [#261](https://github.com/hvckfy/Rattle-Fang/issues/261) is complete for its scoped driver acceptance.

## Using a pool in Fang

The [independent Fang application consumer](tests/fang-consumer/app_example.rt) builds the two separate modules and captures an owned pool in a handler. The handler checks out a session, uses a request-path capture as a typed Bind parameter, returns only a fixed application error if the database fails, and releases/reset the session. It is exercised against the disposable backend by the hosted workflow. A real application must use a reviewed authenticated transport rather than the test-only trust constructor.

## Limits

| Resource | Bound |
| --- | ---: |
| Incoming frame length, including its length word | 1 MiB |
| Total reply wire bytes per query | 4 MiB |
| Result rows | 1024 |
| Columns and parameters | 128 |
| SQL bytes | 64 KiB |
| Startup identity string | 63 bytes |
| Operation and checkout timeouts | greater than zero, at most 60 s |
| Pool slots | 1–32 |

The deadline covers all partial I/O in one operation. Connection startup also has a total message and byte limit. The row limit caps both the server Execute request and the accumulated rows. The reply limit is a wire-byte bound, not an exact allocator-residency guarantee.

## Build and verification

This module declares version 0.1.0 independently of Fang. The hosted workflow uses the official prebuilt Rattle compiler at `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1, and standard Ubuntu 24.04. It validates protocol boundaries, exercises [malformed peers and deadlines](tests/peer.rt), and runs the [executable integration](tests/backend.rt) against disposable PostgreSQL 17.6 services on loopback, with the workflow pinning the observed image digest. The scoped native and secure package checks passed in hosted CI; wider server compatibility and production readiness are not claimed.

The Rattle Rust dialect uses bounds checks and the proof-enabled build checks its memory-safety obligations, not a handwritten functional correctness theorem for PostgreSQL, server semantics, absence of every runtime panic, side-channel guarantees or production security. There is no foreign cryptographic dependency in this slice.

Protocol definitions come from the official [message formats](https://www.postgresql.org/docs/17/protocol-message-formats.html) and [message flow](https://www.postgresql.org/docs/17/protocol-flow.html).

The package is part of the repository's [Apache-2.0 licensed source](../../LICENSE).
