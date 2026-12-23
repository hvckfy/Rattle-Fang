# Fang Redis over OpenSSL

An optional independently versioned adapter for `fang_redis` over the separate `fang_tls_openssl` transport. The standard Redis package and core Fang build remain independent of native TLS.

Use `TlsConnector::new(address, identity, ca_file)` with a pre-resolved socket address, expected certificate DNS name or numeric IP, and explicit CA bundle. `connect(&options)` establishes TLS and verifies the peer before the driver can authenticate or send Redis commands. `pool(options, capacity)` uses the same bounded connection pool. A failed connect does not fall back to plaintext. The endpoint address and certificate identity are separate; obtain the address through a trusted resolution mechanism.

TLS 1.2 and 1.3 are supported; OpenSSL verifies the configured peer identity and CA trust. Certificate identity, trust-file and other handshake failures return redacted `Error::Transport`; backend AUTH failures return `Error::Authentication`. The TLS adapter inherits RESP2, frame, pipeline, timeout, pool and no-retry limits from the default driver. The adapter passes the remaining monotonic timeout to each transport call; the connector covers handshake and identity checks in the initial deadline.

The module is version 0.1.0; it uses Fang Redis 0.1.0 and Fang TLS OpenSSL 0.1.0 with the same pinned Rattle toolchain. The module's local path overrides exercise the checked-out versions in hosted CI, not a released package. OpenSSL is foreign trusted code and is not proven by Rattle; the TLS dependency documents its exact toolchain/linker/foreign assumptions. No production security certification or end-to-end cryptographic proof is claimed.

The service fixture creates ephemeral CA and server certificates for pinned Redis and Valkey, tests matching DNS and IP identities, rejects unrelated CAs and mismatched identities, exercises auth, binary values, pipeline, forced connection dropout, replacement acquisition without replaying a non-idempotent command, and pool disposal. No remote services or actual credentials are used by tests. [Exact hosted run 51143362959](https://github.com/hvckfy/Rattle-Fang/actions/runs/51143362959) on `a01870e` passed both pinned Redis 7.2.17 and Valkey 8.0.14 TLS services with the security-fixed OpenSSL packages `3.0.13-0ubuntu3.18` and conditional verdict.

## Consumer setup

Use the pinned toolchain and local module declarations from [MODULE.bazel](MODULE.bazel) for a checkout-based consumer; point local overrides at the four checked-out package roots including the shared optional provider. Use Bazel 9.3.1, the nightly toolchain setting in [.bazelrc](.bazelrc), and use the [shared provider](../../fang-openssl-backend/README.md) selection (private isolated source by default, explicit system compatibility). Depend on `@fang_redis_tls//:fang_redis_tls` and `@fang_redis//:fang_redis` from the consumer target. Keep the native package as the only dependency if TLS is not needed.

```rust
let options = SessionOptions::new(Duration::from_secs(3))?
    .with_credentials(Credentials::password(password)?);
let connector = TlsConnector::new(address, "redis.example.org", ca_file)?;
let pool = connector.pool(options, 4)?;
let mut lease = pool.acquire()?;
let reply = lease.execute(Command::Ping)?;
```

Import `SessionOptions`, `Credentials`, and `Command` from `fang_redis`, `TlsConnector` from `fang_redis_tls`, and `Duration` from `std::time`. Supply the resolved address, password bytes obtained through the application's secret management, and CA file path. Mutual TLS/client certificate authentication and automatic credential-memory zeroization are not implemented. See [the hosted backend fixture](tests/backend.rt) for a complete executable example.
