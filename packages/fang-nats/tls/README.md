# Fang NATS over OpenSSL

An optional independently versioned adapter for `fang_nats` using the separately reviewed `fang_tls_openssl` transport. The native module and Fang core remain free of foreign dependencies.

The server must enable `tls.handshake_first: true`, so certificate verification succeeds before any protocol metadata or credentials are exchanged. This adapter does not implement legacy plaintext-INFO TLS upgrade, mutual TLS, NKeys/JWT, automatic plaintext fallback or automatic credential-memory zeroization.

Use the [module declarations](MODULE.bazel), Bazel 9.3.1 and the nightly toolchain setting in [.bazelrc](.bazelrc). In a checkout-based consumer, point the local overrides at the four checked-out module roots including the shared provider and depend on `@fang_nats_tls//:fang_nats_tls` and `@fang_nats//:fang_nats`. Use the [shared provider](../../fang-openssl-backend/README.md) selection on supported Ubuntu 24.04 amd64 (private isolated source by default; explicit system compatibility mode). The module is not a published registry package.

```rust
let options = Options::new(Duration::from_secs(3))?
    .with_credentials(Credentials::user_password(user, password)?);
let connector = TlsConnector::new(address, "nats.example.org", ca_file)?;
let mut client = connector.connect(&options)?;
let token = client.subscribe(b"events.*", None)?;
let message = client.receive(token)?;
```

Supply the resolved socket address, expected certificate DNS name or numeric IP, and explicit CA file. Import `TlsConnector` from `fang_nats_tls`, `Options` and `Credentials` from `fang_nats`, and `Duration` from `std::time`. TLS 1.2/1.3, explicit trust, identity verification and redacted transport errors are inherited from the reviewed shared adapter; application authentication occurs inside TLS. A certificate mismatch or invalid trust returns `Error::Transport`, server credential failure returns `Error::Authentication`. The client retains the native operation deadlines and resource bounds.

The hosted integration runs a pinned NATS server with JetStream enabled and TLS-first configured and exercises Core NATS plus a durable JetStream bind, fetch and confirmed ACK over that transport; ephemeral certificates and token authentication are fixture-only (the native integration tests user/password authentication). The [exact hosted run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51155626335) on `0558e107` confirmed NATS 2.14.11, OpenSSL system packages `3.0.13-0ubuntu3.18`, actual Core and durable pull/ACK. The conditional Rattle verdict names the OpenSSL foreign contracts and is not an end-to-end cryptographic proof. No production security certification is claimed.
