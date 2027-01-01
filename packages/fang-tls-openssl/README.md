# Optional OpenSSL 3 adapter

`fang_tls_openssl` 0.1.0 is a separate experimental outbound client transport and SCRAM-SHA-256 primitive package. It does not depend on Fang, and Fang's core and native client builds do not depend on it. It is not an HTTP server TLS implementation.

## Build and verification

Use the repository's pinned prebuilt Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1, and the [shared optional OpenSSL backend](../fang-openssl-backend/README.md). Default selection builds the authenticated OpenSSL 3.5.10 source privately, without system libraries or automatic system configuration. For the explicit system compatibility mode add `--@fang_openssl_backend//:mode=system` to the consuming root's build; the supported Ubuntu 24.04 amd64 reference uses the exact security-maintained `3.0.13-0ubuntu3.18` [installer](ci/install-openssl.sh) ([USN-9466-1](https://ubuntu.com/security/notices/USN-9466-1)). Do not downgrade a security-fixed installed package; re-review a changed pin. Both modes use the same Rattle foreign-image toolchain and C interface.

Build the library in this module using `bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:fang_tls_openssl`. An optional downstream Bazel module can depend on `fang_tls_openssl` at a reviewed commit using a source override with `strip_prefix = "packages/fang-tls-openssl"` (or a local source override during development). Also declare the matching independently versioned `fang_openssl_backend` module and its reviewed source override in the consumer root; all optional packages in the image must use one selection. Declare the same pinned Rattle toolchain and foreign-image tooling in the consumer root; select the nightly channel with `build --@rules_rust//rust/toolchain/channel=nightly` in the consumer root's .bazelrc. The module is not published to a registry.

A consumer target that links TLS must use `cc_deps = []` and name the imported contracts, `axioms = ["fang_tls_openssl::ffi::*"]`; it should set a sufficient foreign stack and `fallback = False` for the conditional verdict. A normal native driver does not add these attributes or this dependency.

## Transport

`TlsStream::connect(&SocketAddr, identity: &str, ca_file: &str, timeout: Duration)` connects to a caller-resolved IP address, with the remaining TCP establishment budget applied to the TLS handshake. `TlsStream::upgrade(stream: TcpStream, identity: &str, ca_file: &str, timeout: Duration)` consumes a connected socket after an explicit application-protocol upgrade (for example a PostgreSQL SSLRequest response). Do not retain or use a cloned handle to this socket. On failure it is closed, with no plaintext fallback.

The caller supplies the expected identity as a nonempty ASCII DNS name (IDNs in A-label form) or numeric IPv4/IPv6 address; DNS resolution is intentionally outside this API. DNS identity is sent as SNI and validated against the certificate SAN; numeric addresses use IP SAN and omit SNI. Partial-label wildcards and Common Name fallback are disabled. The caller supplies one explicit regular PEM trust bundle (maximum 8 MiB at open). No permissive certificate or identity mode exists. Trust configuration and local file integrity are the caller's responsibility. The API supports TLS 1.2 and 1.3, intersected with stricter inherited protocol/cipher/group/signature settings in system mode (no widening an empty configured range). The isolated default uses the reviewed classical groups, cipher and signature profile rather than enabling hybrid or ML-DSA negotiation. OpenSSL security level is at least 2, a 16-certificate verification-depth ceiling and 256 KiB certificate-list ceiling (system mode retains smaller inherited limits), no compression or renegotiation. Inherited permissive options for legacy insecure renegotiation, unexpected EOF, extended master secret, encrypt-then-MAC and resumption without (EC)DHE are explicitly cleared. It does not expose client certificates, session resumption, early data, custom trust callbacks, revocation checking or certificate pins.

Use `read_with_timeout(&mut self, &mut [u8], Duration)` and `write_with_timeout(&mut self, &[u8], Duration)` for partial progress (maximum 1 MiB per operation). Positive timeouts up to 24 h bound the nonblocking socket operations and all repeated WANT_READ/WANT_WRITE waits using a monotonic deadline. Local certificate loading and scheduler/cryptographic work do not have a hard real-time bound. An empty buffer is a no-op; clean TLS close_notify returns EOF; unexpected EOF and malformed records are errors. OpenSSL reads ahead, so one system call can take a whole record and any further records that have arrived. The shim asks OpenSSL before it waits for the socket. Do not poll the socket elsewhere to learn whether data is available. The deadline is rechecked even when OpenSSL reports successful transfer or clean EOF. A late successful transfer is treated as a timeout and cannot be retried on that stream. Timeout, I/O or protocol failure closes the transport permanently, including when a partial TLS write cannot safely be retried. Callers must compute remaining time before each repeated partial operation to enforce an overall protocol deadline. Dropping the stream releases the foreign object and TCP connection without a blocking shutdown exchange. Drive application protocol completion before dropping it. The pinned Rattle executable runtime ignores SIGPIPE; an application embedding Rattle in a shared library must ensure writes to closed peers do not terminate its process. The adapter does not change process-wide signal disposition.

## Cryptographic primitives

The optional package exposes SHA-256, HMAC-SHA-256, PBKDF2-HMAC-SHA256 (32-byte output), secure random filling, and equal-length constant-time comparison through OpenSSL. Inputs and random output are bounded to 1 MiB, PBKDF2 to 1..=1,000,000 iterations. Protocol code must enforce its own iteration floor, validate peer data, avoid logging secrets and manage credential memory appropriately. Length equality is public. `cleanse(&mut [u8])` delegates to OpenSSL to wipe the supplied buffer only; it cannot erase other copies or guarantee complete credential erasure. No automatic wiping of caller buffers is promised.

## Proof boundary

Run `bazel test --override_module="rattle=$RATTLE_WORKSPACE" //:tls_policy_test //:shim_contracts_test`
in this module with each provider. The [native tests](tests/shim_contracts.c)
include the production shim in a separate test translation unit. They
exercise clock and poll boundaries, C string and DNS limits, SNI selection,
regular-file and CA size checks, identifier exhaustion, concurrent close,
stale handles and late reads. The tests script clock, poll, CA loader and
read results to isolate the transitions. The [TLS peer](tests/tls_integration.py)
exercises the actual library and certificate validation.

The registry grants a single borrow per handle. Close either removes an
idle entry or marks a busy one for disposal on release. The wrapper must
retain sole use of the socket until that disposal. Input and output
buffers live through the call only. Callers must discard the entire
operation on error even if the native provider already touched its output.
The deadline calculation assumes a normalized nonnegative monotonic
clock sample representable in milliseconds. It checks budget addition
and recomputes the remaining time after an interrupted poll.

The Rattle wrapper is checked with proofs enabled and a verdict explicitly naming the private foreign imports. Numeric session IDs are validated in the C shim and never reused. The wrapper retains the owned TCP socket until it releases the foreign TLS object. The C boundary assumes OpenSSL and system libraries implement their contracts; the Rattle theorem does not prove C, OpenSSL, cryptographic algorithms, TLS protocol correctness, kernel behavior or certificate trust. It also assumes the shim confines reads/writes to the supplied slices, does not retain slice pointers, returns normally, and respects ownership and synchronization. All FFI calls are private and the C shim checks identifiers and size bounds. No proof setting changes in Fang or ordinary drivers.

The transport methods and standalone crypto functions are designed to be callable behind a driver's native transport/crypto interface. A future native Rattle implementation can implement that interface without this dependency. The separate [buffered HTTPS pilot](../fang-https-openssl/README.md) covers serving; [persistent HTTPS](../../docs/HTTPS_EVALUATION.md) remains distinct from this outbound client adapter. Historical security-fixed system pin runs verified Redis/Valkey, PostgreSQL and NATS clients; the selected-provider workflows verify both native backend selections; the package-specific docs record their service evidence.

Official API references: [client hostname checks](https://docs.openssl.org/3.0/man3/SSL_set1_host/), [nonblocking handshake](https://docs.openssl.org/3.0/man3/SSL_connect/), [TLS writes](https://docs.openssl.org/3.0/man3/SSL_write/), [PBKDF2](https://docs.openssl.org/3.0/man3/PKCS5_PBKDF2_HMAC/), and [Rattle FFI contracts](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/compiler/backend/abi/ffi/README.md).
