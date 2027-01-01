# Hybrid TLS key establishment

The [#380 evaluation](https://github.com/hvckfy/Rattle-Fang/issues/380) finds that
the [isolated backend](../packages/fang-openssl-backend/README.md) can negotiate
`X25519MLKEM768` with verified server identity and ALPN `h2`. Keep the ordinary
Fang profiles unchanged. Only the test contexts below opt in. Fang exposes no
hybrid TLS setting.

[RFC 10024](https://www.rfc-editor.org/rfc/rfc10024.html#section-7.1) assigns
TLS group 4588 (`0x11ec`) to X25519 with ML-KEM-768. [FIPS 203](https://csrc.nist.gov/pubs/fips/203/final)
defines the KEM. The certificate and CertificateVerify in this test still use
classical ECDSA P-256. Neither server authentication nor token signatures become
post-quantum through this group choice.

## Policy tested

| Test context | Version and group selection | Classical-only peer |
| --- | --- | --- |
| Ordinary | Existing TLS 1.2–1.3 [classical profile](../packages/fang-openssl-backend/include/fang_openssl_backend/tls_profile.h) | Unchanged |
| Preferred | TLS 1.3, `*X25519MLKEM768/*X25519` | Allow X25519 in the same handshake and report the group |
| Required | TLS 1.3, `X25519MLKEM768` only | Refuse |

Both opt-ins require local hybrid capability. Apply the existing transport
profile first. On the isolated provider, require successful
[`SSL_CTX_set1_groups_list`](https://docs.openssl.org/3.5/man3/SSL_CTX_set1_curves/)
without the optional-name prefix. In preferred mode the client sends both
shares and the server gives the hybrid tuple priority. Reject TLS 1.2 in both
modes, with no second connection or policy change on failure. Check the actual
[`SSL_get0_group_name`](https://docs.openssl.org/3.5/man3/SSL_get0_group_name/),
TLS version and ALPN after a fresh handshake on each peer. An unknown or
disallowed group fails admission. Require a trusted server chain and the
expected SAN even on classical fallback. Disable resumption and early data.

Use the [signed source pin](../packages/fang-openssl-backend/provenance/source-pin.txt)
for [OpenSSL 3.5.10 LTS](https://openssl-library.org/source/)
([Apache-2.0](https://openssl-library.org/source/license/)). Verify the archive,
checksum and signature again on updates and repeat the provider gates and this
matrix. Keep the system compatibility backend outside the opt-in. The supported
Ubuntu OpenSSL 3.0 reference lacks the group, and a system policy must never be
overwritten to enable it. No second OpenSSL family belongs in the same process.

## Reproduce the native test

On Linux x86-64, use the output directory from the existing
[private build](../packages/fang-openssl-backend/build-provider.sh) with
[authenticated source](../packages/fang-openssl-backend/provenance/verify-source.sh).
The test needs a C compiler, `readelf`, Python 3.11+ with SSL and the OpenSSL
CLI for disposable certificates. From the repository root run

```sh
python3 -IB packages/fang-openssl-backend/tests/hybrid/evaluate.py "$ISOLATED_PROVIDER"
```

The [driver](../packages/fang-openssl-backend/tests/hybrid/evaluate.py) uses
local socket pairs. It builds [the peer](../packages/fang-openssl-backend/tests/hybrid/policy.c)
against the private archives, checks the ELF dependencies and uses temporary
files for the CA and leaf. The peer applies the [client TLS policy](../packages/fang-tls-openssl/tls_policy.h)
and [server configuration and H2 admission](../packages/fang-https-openssl/shim.c).
Two processes check group agreement. An additional Python client uses its own
system library in a separate process.

The Debian 13 amd64 run with isolated and system OpenSSL 3.5.10 passed 25 cases.
They covered the seven accepted profile combinations, both directions of
required/classical refusal, both directions of TLS 1.2 refusal for both opt-ins,
wrong CA and DNS identity for each opt-in and both classical fallback directions,
a truncated handshake, and three external-client cases.
The external client forced X25519 for preferred success
and required refusal, then used its normal offer for required hybrid success.
The host OpenSSL 3.0 refusal path still needs its own run. This checks separate
bindings and library images from the same upstream implementation.

## Resource observations

One shared Debian VM run, three pairs, no load isolation. Each side ran in a
fresh process per round. Each round used eight warm-ups and 128 full handshakes
on a reused local stream with fresh SSL objects. Both endpoints offered one
group and TLS 1.3 only. Values are per-round medians for `SSL_do_handshake`,
excluding context setup and shutdown. Memory is process peak RSS from Linux
`VmHWM`. Bytes are complete TLS output per peer through handshake completion.
Every numeric pair is client / server.

| Round | Group | Wall µs | CPU µs | Bytes | Peak KiB |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 | X25519 | 725 / 788 | 479 / 289 | 312 / 816 | 7556 / 7464 |
| 2 | X25519MLKEM768 | 875 / 935 | 568 / 346 | 1488 / 1904 | 7472 / 7472 |
| 3 | X25519MLKEM768 | 930 / 999 | 600 / 391 | 1488 / 1904 | 7348 / 7516 |
| 4 | X25519 | 709 / 761 | 472 / 285 | 312 / 816 | 7404 / 7468 |
| 5 | X25519 | 757 / 826 | 507 / 313 | 312 / 816 | 7572 / 7420 |
| 6 | X25519MLKEM768 | 965 / 1038 | 621 / 402 | 1488 / 1904 | 7396 / 7480 |

The run used these SHA-256 prefixes, printed by the driver to identify its
inputs. Driver `68ea11300cbe`, peer `c061195d92ea`, HTTPS shim `89f835c01f30`,
TLS policy `ac3816af2b78`, profile `79780bba2e7e`, libssl `fd7f84bc6e5a`,
libcrypto `5be40119d36b`.

The first run showed more CPU time in all three hybrid rounds than in their
paired controls. A second run against the Bazel-built archives with the same
digests passed the 25 cases and repeated the six rounds. In the middle pair
hybrid was faster on both peers (483 / 296 µs CPU against 551 / 334 µs).
The other two pairs went the opposite way. Peak RSS ranges overlapped. Do
not infer a stable CPU or latency penalty from these shared-host timings.
In both runs the hybrid handshake sent 1,176 additional bytes from the client
and 1,088 from the server relative to the corresponding control. These data
cannot predict network fragmentation, retry costs, request throughput, high
concurrency, or per-connection memory limits.

## Before exposing a setting

Keep the existing [HTTPS](HTTPS_EVALUATION.md) and [HTTP/2](HTTP2_EVALUATION.md)
limits, owner state, certificate verification, immutable credential generation,
deadlines and readiness budgets. Require separate approval for an opt-in API
or new foreign calls. Bind policy selection and negotiated-group admission to
proved production Rattle state transitions before application I/O. Repeat the
proof-enabled client and server checks, real encrypted HTTP exchanges and
capacity tests under contention. Review the larger handshake against
fragmentation and timeout limits without increasing them by default.

This fixture bypasses the Rattle owner, uses blocking socket pairs and does
not send HTTP requests. It establishes no QUIC or HTTP/3 behavior. OpenSSL,
its reported negotiation, the certificate verifier and the operating system
remain trusted foreign components. No new Rattle proof, FIPS validation or
cryptographic assurance follows from these finite tests.
