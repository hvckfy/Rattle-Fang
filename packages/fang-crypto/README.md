# Fang crypto provider (optional, 0.1.0)

`fang_crypto` is a standalone bounded symmetric message-authentication provider over the existing [optional OpenSSL adapter](../fang-tls-openssl/README.md). Fang core does not depend on it. This first HMAC-SHA-256 slice is not a JOSE/JWT implementation, password hashing utility, public-key signing interface, encryption, key agreement, or post-quantum provider. Asymmetric capabilities remain separately gated under [#374](https://github.com/hvckfy/Rattle-Fang/issues/374). No new foreign interface or cryptographic algorithm implementation is introduced.

## Use

```rattle
use fang_crypto::{Error, HmacSha256Key};

fn example(secret: &[u8], message: &[u8], received: &[u8]) -> Result<bool, Error> {
    let key = HmacSha256Key::import(secret)?;
    key.verify(message, received)
}
```

`HmacSha256Key::import` owns one copy of raw key bytes, 32 through 1,024 bytes. The minimum follows the [RFC 7518 HMAC SHA-256 key-length rule](https://www.rfc-editor.org/rfc/rfc7518#section-3.2); length alone does not establish key entropy or trust. Prefer `generate()` for a new 32-byte provider-generated random key. Imported input remains caller-owned; the caller must manage and cleanse its own buffers. Both authentication and verification require the same secret; a MAC is not an asymmetric signature and a verifier can also create a MAC. There is no raw-key accessor, clone, debug formatting, algorithm selection string, truncation or fallback. Do not retain a key longer than needed; rotation, persistence, distribution, key selection and identity policy belong to the application. This package deliberately does not export generated keys or offer a key store. A generated key is useful for ephemeral secret ownership in the current process.

`authenticate(message)` produces a full 32-byte `MacTag`, with public read-only bytes; `verify(message, supplied_tag)` rejects any non-32-byte tag (false) and delegates equal-length comparison to the approved OpenSSL constant-time primitive. Messages are bounded to 1 MiB; oversized messages, invalid import lengths or provider failures return redacted typed errors. No verification error is an approval. Public message/tag lengths are observable. The equality operation is delegated, not a proof of whole-call timing. Authenticate protocol-framed messages with application-specific domain/context binding; replay prevention and token claims are not part of this package.

The private key buffer is cleansed on drop, including a failed generate, with no known reallocation during generation/import. OpenSSL may make internal copies; the compiler, allocator, system, panic/process termination and caller copies prevent a guarantee of total erasure. No locked-memory or hardware key-residency claim. Reusing an immutable key for concurrent MAC operations does not share mutable provider contexts in this wrapper.

## Build and evidence

Use the separately versioned module and the existing reviewed [OpenSSL adapter pin](../fang-tls-openssl/README.md), Ubuntu 24.04 OpenSSL `3.0.13-0ubuntu3.18` ([USN-9466-1](https://ubuntu.com/security/notices/USN-9466-1)), Apache-2.0, pinned Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1. The source module is not published to a registry; a consuming root can use the [independent consumer module](consumer/MODULE.bazel) as a local override example. No extra library, FFI contract or core dependency is added. Reuse the adapter's security update policy: a newer APT candidate requires explicit review and a verified pin update, not downgrade.

The [native size-admission helpers](src/policy.rt) state exact key, message and tag-size predicates in production-used proof contracts. The HMAC wrapper invokes only the existing adapter HMAC, randomness, equality and cleanse functions. The conditional verdict of a linked consumer includes the full existing adapter crate's ten foreign contracts (including unused TLS, SHA-256 and PBKDF2), not only the four callsites. The explicit exact allowlist does not introduce any new foreign symbol; its assumptions include no retained borrowed pointers and initialized outputs. No Rattle theorem proves OpenSSL, cryptographic strength, random entropy, constant time, system behavior or total secret erasure. Finite tests use the published full-length [RFC 4868 AUTH256-1](https://www.rfc-editor.org/rfc/rfc4868#section-2.7.2.1) and [RFC 4231 cases 6–7](https://www.rfc-editor.org/rfc/rfc4231#section-4.7) fixed vectors, invalid inputs, wrong keys/messages/tags, generated keys, concurrency and an independent module consumer. The initial [hosted workflow](../../.github/workflows/fang-crypto.yml) provides the exact evidence; do not treat a proof-enabled build alone as a cryptographic theorem.
