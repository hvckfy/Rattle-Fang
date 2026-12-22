# Fang Redis over OpenSSL

An optional independently versioned adapter for `fang_redis` over the separate `fang_tls_openssl` transport. The standard Redis package and core Fang build remain independent of native TLS.

Use `TlsConnector::new(address, identity, ca_file)` with a pre-resolved socket address, expected certificate DNS name or numeric IP, and explicit CA bundle. `connect(&options)` establishes TLS and verifies the peer before the driver can authenticate or send Redis commands. `pool(options, capacity)` uses the same bounded connection pool. A failed connect does not fall back to plaintext. The endpoint address and certificate identity are separate; obtain the address through a trusted resolution mechanism.

TLS 1.2 and 1.3 are supported; OpenSSL verifies the configured peer identity and CA trust. Certificate identity, trust-file and other handshake failures return redacted `Error::Transport`; backend AUTH failures return `Error::Authentication`. The TLS adapter inherits RESP2, frame, pipeline, timeout, pool and no-retry limits from the default driver. The adapter passes the remaining monotonic timeout to each transport call; the connector covers handshake and identity checks in the initial deadline.

The module is version 0.1.0; it uses Fang Redis 0.1.0 and Fang TLS OpenSSL 0.1.0 with the same pinned Rattle toolchain. The module's local path overrides exercise the checked-out versions in hosted CI, not a released package. OpenSSL is foreign trusted code and is not proven by Rattle; the TLS dependency documents its exact toolchain/linker/foreign assumptions. No production security certification or end-to-end cryptographic proof is claimed.

The service fixture creates ephemeral CA and server certificates for pinned Redis and Valkey, tests matching DNS and IP identities, rejects unrelated CAs and mismatched identities, exercises auth, binary values, pipeline, forced connection dropout, replacement acquisition without replaying a non-idempotent command, and pool disposal. No remote services or actual credentials are used by tests.
