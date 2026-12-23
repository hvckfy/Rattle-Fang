# Experimental shared OpenSSL backend selection

This is an isolated source-build and selection pilot for [#433](https://github.com/hvckfy/Rattle-Fang/issues/433). It is **not yet used by Fang's shipping adapters**, not a registry release, not a Rattle FFI or a dependency of core. The first slice tests the proposed canonical native dependency and captures the existing adapters' classical baseline; migration, combined proved Rattle integration, complete compatibility and resource evidence remain open.

## One selection at the consuming root

The independent module `fang_openssl_backend` version 0.1.0 provides one native target `@fang_openssl_backend//:openssl`. The module's version describes this wrapper; the private OpenSSL source version is 3.5.10.

* Default `isolated`: signed, source-pinned, private PIC static archives; no system OpenSSL headers/libraries or system installation. Build configuration disables external DSO loading and automatic OpenSSL configuration loading (`no-dso no-autoload-config`). This deliberately ignores inherited system OpenSSL config. No FIPS claim.
* Explicit `system`: the existing supported distribution OpenSSL 3 compatibility family. Hosted reference pins the Ubuntu 24.04 amd64 3.0.13-0ubuntu3.18 package. The mode inherits administrator configuration and does not fall back from an isolated build failure. It will require actual stricter-policy preservation by Fang's adapters when the migration lands; this pilot tests native library behavior only.
* Never select two backend module versions or link an independent second libssl/libcrypto family in the same process. Selection is a Bazel target-graph choice, not a runtime switch. The two implementations are private; the supported graph uses the single public CcInfo target. Arbitrary prelinked native extensions are not guaranteed compatible. First-party negative graph and compile checks are not a general inspection of every possible external image.

The [independent consumer](tests/consumer/MODULE.bazel) is a separate Bzlmod root. For the checked-out repository:

```sh
cd packages/fang-openssl-backend/tests/consumer
bazel build //:combined_probe
bazel build --@fang_openssl_backend//:mode=system //:combined_probe
```

These are separate configurations and processes. A consumer outside the checkout must add a direct `bazel_dep` on this wrapper and a matching immutable source/local override from a reviewed Fang revision so the flag has the canonical module mapping; this pilot does not publish an unavailable registry entry. All adapters in a future combined consumer must resolve that same backend. Do not mix the two configurations' prelinked artifacts.

## Source and hosted verification

The [source pin](provenance/source-pin.txt) is shared with the separate [feasibility pilot](../fang-openssl35/README.md). The source repository authenticates the exact OpenSSL archive SHA-256, published checksum and detached signature against the reviewed official primary certificate. Signature metadata is not executed. The private sandbox build uses the reviewed Ubuntu amd64 host compiler, Perl, make and GPG; the compiled artifacts are not downloaded, installed globally or in the Fang source release. The wrapper currently disables shared remote/disk build caching for the native provider action; host tools are still implicit, so do not claim hermetic or bit-identical compiled output across hosts. Keep source identity, compile configuration, and actual evidence together. Re-verify security fixes before pin updates; do not silently use newer or older host libraries as fallback.

The [hosted workflow](../../.github/workflows/fang-openssl-backend.yml) exercises separate default and system configurations, independently declared native consumers, header/runtime version and selected link graph, source absence in the system build, static/shared ELF and live map evidence, strict config behavior, negative mixed-graph analysis without linking the mixed image, inert external provider refusal, and finite actual crypto/TLS capability tests. The system reference lacks ML-DSA-65 and ML-KEM-768; explicit requested PQ capability must be unsupported rather than silently fall back. The candidate must rerun the six selected upstream recipes with the isolation flags. The separate legacy lane observes current proved-adapter TLS 1.2/1.3 handshakes and ALPN on loopback. No key material or packet payloads are retained by negotiation capture.

The actual implementation gates remain in [#433](https://github.com/hvckfy/Rattle-Fang/issues/433): preserve existing measured classical defaults for ordinary isolated transport (do not implicitly enable hybrid defaults), preserve and test stricter system-admin policy in the production adapters, migrate all optional secure roots together, independently validate the final Rattle foreign-image link, verify actual backends and unchanged conditional axioms, and document compatibility. [#378](https://github.com/hvckfy/Rattle-Fang/issues/378) and [#380](https://github.com/hvckfy/Rattle-Fang/issues/380) are separate post-quantum features; this pilot is not their implementation. No production runtime dependency has changed.
