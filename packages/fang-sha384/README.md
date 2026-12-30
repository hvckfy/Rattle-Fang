# Bounded SHA-384 integrity adapter (optional, 0.1.0)

`fang_sha384` is an independent optional Rattle module for hashing
reviewed migration source bytes. It uses the existing selected
[OpenSSL backend](../fang-openssl-backend/README.md) and does not add a
cryptographic implementation, a second provider, a core dependency,
or a dependency to the default SQLite driver.

## API

```rust
use fang_sha384::sha384;

let digest = sha384(b"SELECT 1;")?;
```

`sha384(&[u8]) -> Result<[u8; 48], Error>` accepts at most 65,536 bytes,
including an empty slice and byte strings containing zero bytes.
There is no encoding conversion, normalization, partial digest, streaming
context or algorithm selection. It returns `Error::InputTooLarge` before
the foreign call for an oversized input, and `Error::ProviderFailure`
if the selected OpenSSL provider does not return a complete SHA-384 digest.
It never falls back to another algorithm or provider.

The private C shim checks its input and output lengths, computes into a
local digest buffer, and copies exactly 48 bytes only on complete provider
success. Slice pointers are borrowed for the synchronous call and are
not retained. It uses one fixed unkeyed SHA-384 operation through the
OpenSSL EVP API; this does not add keyed hashing, encryption, signatures,
sessions, networking or a general cryptographic provider interface.

## Build and verification scope

Build the module using the pinned Rattle revision
`3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1 and the existing
nightly foreign-image settings in this module:

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:fang_sha384
bazel test --override_module="rattle=$RATTLE_WORKSPACE" //:sha384_test //:shim_test
```

The same targets accept the explicit existing system provider selection
`--@fang_openssl_backend//:mode=system` in the separately supported
system environment. The default uses the shared isolated provider;
do not link a second provider in a process. A downstream root selects
the optional module and the matching separately versioned
`fang_openssl_backend` from the same reviewed source, and retains the
pinned Rattle and foreign-image tooling. The source module is not a
registry release.

A proof-enabled consumer must name exactly the private foreign import
`fang_sha384::ffi::fang_sha384_digest`, use a sufficient foreign stack
and disable fallback. The wrapper and shim expose no foreign pointer,
retained input or mutable provider state. The conditional foreign
contract assumes the selected C/OpenSSL implementation respects valid
slice bounds, returns normally and supplies the claimed digest on
success. A proof-enabled build does not prove SHA-384 cryptographic
correctness, the native implementation or a wall-clock bound.

The native tests use the published [NIST SHA-384 examples](https://csrc.nist.gov/CSRC/media/Projects/Cryptographic-Standards-and-Guidelines/documents/examples/SHA2_Additional.pdf)
and [OpenSSL 3.5.10 digest vectors](https://github.com/openssl/openssl/blob/openssl-3.5.10/test/recipes/30-test_evp_data/evpmd_sha.txt)
for exact short, multiblock and zero-byte padding boundary digests.
They exercise the exact input ceiling and refusal one byte beyond it.
The C shim test compares wrapper outputs with the selected provider's
direct SHA-384 result over fixed input lengths through the ceiling,
checks that a successful call writes no byte beyond the digest, and
that invalid input/output lengths and null pointers do not publish output.
This same-provider equivalence is not an independent cryptographic oracle;
the published known-answer cases provide independent expected bytes.
The [package workflow](../../.github/workflows/fang-sha384.yml) builds this
module and executes both test targets on separate Ubuntu 24.04 runners
with the isolated and pinned system provider modes. It runs only for
relevant pull requests and pushes to `master`; it uses the existing
pinned Rattle setup, no shared proof cache, and no new provider setup.
Both selected provider jobs completed successfully in the [exact hosted run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52510027528)
on `bf95cfad2f361e230abd23bdfcde663de5abb4ac`; their native build and bounded
known-answer/shim test steps report success. This is provider evidence for
that head, not verification of the separate SQLite migration adapter.

This module supplies only the integrity primitive for a later explicitly
selected migration consumer under [#385](https://github.com/hvckfy/Rattle-Fang/issues/385).
It does not inspect or apply migrations, accept SQL paths, create a ledger,
access a database, establish authorization or prove SQLx compatibility.
