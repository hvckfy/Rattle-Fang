# fang-jose: bounded HS256 JWT profile

Optional, independently versioned package for compact signed JWTs. Adding Fang alone does not pull in this package, OpenSSL, network I/O or a clock. This is **one explicitly configured HS256 profile**, not a general JOSE implementation. It delegates the entire MAC operation and fixed-length comparison to the existing `fang-crypto` provider. No cryptographic primitive is implemented here.

## Trust boundary

`Hs256Profile::new(key, typ, issuer, audience, skew_seconds)` binds exactly one caller-supplied HMAC key to HS256 and one issuer, token type and expected audience. Do not select these inputs from a submitted token. A verifier has the same secret used to sign; HMAC is not an asymmetric signature. Use independent high-entropy secrets for unrelated token purposes and issuers. The application owns trusted time, key rotation, authorization, replay controls and revocation. Signing makes claims authentic, **not confidential**.

`UnverifiedToken::from_bytes` bounds a borrowed compact input and exposes no claims. `profile.verify(token, now)` parses the bounded untrusted header, enforces the HS256/type allowlist and checks the full 32-byte tag over the original encoded `header.payload` before decoding the claims object. Only a verified, policy-valid result can be used as `VerifiedClaims`. Its values are still application data: apply the endpoint's authorization rules to them. Never log keys or bearer tokens. `profile.sign(claims_json, now)` applies the same claims profile and signs the original supplied JSON using a generated protected header. Neither API fetches keys, chooses algorithms dynamically, consults environment configuration or obtains OS time.

## Supported inputs

| Limit or rule | Behavior |
| --- | --- |
| Compact input | At most 8192 bytes and exactly three nonempty unpadded base64url segments. Only the URL-safe alphabet and canonical tail bits are accepted. |
| Header | At most 512 decoded bytes. Exactly one `alg` equal to `HS256` and one `typ` equal to the configured value. Any other member is rejected, including `kid`, `jwk`, remote key references, `crit`, and `b64`. |
| Token type | 1–64 ASCII letters, digits or `+ - . / _`; exact case-sensitive match. Distinct token types should have distinct configured contexts. |
| Claims | At most 4096 decoded bytes. Exactly one each of `iss`, `aud`, `exp`. Optional `sub`, `nbf`, `iat`, `jti`. Unknown/custom claims and nested objects are rejected rather than ignored. |
| JSON strings | Nonempty, valid UTF-8, at most 256 decoded bytes, no control characters. JSON escapes and valid surrogate pairs are decoded before comparing characters. Duplicate names, including escaped aliases, are rejected. No Unicode normalization or URI canonicalization. |
| Audience | One string or 1–8 distinct strings; at least one must match the configured audience exactly. |
| Dates | Nonnegative integer Unix seconds through `i64::MAX`; fractions, exponent notation, leading zeros and negative values are outside this profile. Trusted `now` has the same range. |
| Clock tolerance | Configured 0–300 seconds. At zero skew `now >= exp` is expired. With skew `now - exp >= skew` is expired once `now >= exp`. Future `nbf` or `iat` may lead `now` by at most skew seconds. If present, both must precede `exp`. Comparisons do not add a leeway value to a potentially maximal timestamp. |
| Output | Redacted error categories only. Claim strings are not logged. No public raw header/claims decoder or unchecked verified constructor. |

JWTs with additional claims or unsupported fields may be valid elsewhere but are deliberately rejected by this narrow profile. It does not implement JWE, nested or detached tokens, unencoded payloads, other algorithms, JWKS discovery, OAuth, or post-quantum signatures.

## Verification scope

Production-linked Rattle scalar contracts cover the compact-size cap, skew cap and the strict/inclusive grace comparisons. They are **not** a proof of the complete parser, identity policy or provider. The provider's existing foreign-import ledger is recorded exactly by the independent consumer; this package introduces no new FFI symbols. Separate bounded native tests exercise JSON decoding, canonical encodings, policy boundaries and the external [RFC 7515 Appendix A.1](https://www.rfc-editor.org/rfc/rfc7515.html#appendix-A.1) MAC vector. That vector intentionally lacks this profile's required audience and includes a private claim, so its MAC is valid but it is not accepted as a verified JWT.

The scoped hosted workflow builds both this package and a separately version-pinned Fang application on Ubuntu 24.04 with the repository's pinned Rattle toolchain and proofs enabled. Its Python standard-library fixture independently signs two public-test-key inputs with different header spacing/order, compares the native signer bytes, and exercises a real Fang route that returns the subject only after verification. Python and the example application are test-only. Report actual run evidence separately from these intended checks.

Standards and policy references: [RFC 7515](https://www.rfc-editor.org/rfc/rfc7515.html), [RFC 7519](https://www.rfc-editor.org/rfc/rfc7519.html), [RFC 8725](https://www.rfc-editor.org/rfc/rfc8725.html), [issue #373](https://github.com/hvckfy/Rattle-Fang/issues/373).
