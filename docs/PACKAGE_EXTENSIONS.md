# Optional packages and static extensions

Choose a package for an explicit capability, not a second framework runtime. Fang extensions are ordinary independently versioned Rattle/Bazel modules compiled into an application. They call the public Fang API described in the [design reference](DESIGN.md#api-reference-unstable). A module can also be independent of Fang, for example a codec or driver. Neither discovery nor adding a module declares a route, opens a connection, starts a worker, or enables middleware.

This is the experimental static source-extension contract tracked by [#392](https://github.com/hvckfy/Rattle-Fang/issues/392), not a new binary ABI, a production readiness claim, or a supported 1.0 API. The [compatibility policy](VERSIONING.md) applies to Fang; each extension publishes its own compatibility and migration policy. Do not rely on private source modules or the compiler's internal interface representation.

## Compose a static extension

Copy the [example package](../tests/consumer/extension-package/README.md) ([module declaration](../tests/consumer/extension-package/MODULE.bazel)), [build rule](../tests/consumer/extension-package/BUILD.bazel), and [library](../tests/consumer/extension-package/src/lib.rt) into an independent module. The example uses only Fang and the Rattle standard library. The application explicitly calls `install(&mut app, path)` before compiling its router; it receives the ordinary route-registration result. It can select a different path or omit the call entirely. The extension adds no dependency, initialization, or dispatch branch to core Fang.

The example's `0.1.0` is a template version, not a published module. Its declared Fang module version is `0.2.0`; that value alone does not distinguish an unreleased checkout from the published tag. The consuming root must choose the exact Fang source and Rattle revision, including the compiler from the [Rattle baseline](STATUS.md#rattle-baseline). Use Bazel `9.3.1` and Rattle commit `3237c1496bb7566637d2bacf51c67d8c984d4e56` for this candidate. Replace the sample's local paths with paths to your exact source checkouts or verified source archives. Root module overrides are not inherited from dependency modules. No registry is required.

From this repository, with the pinned compiler and Rattle source available as `RATTLE_WORKSPACE`, run:

```sh
cd tests/consumer/extension-package
bazel build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:fang_example_extension
cd consumer
bazel test --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false --test_output=errors //:extension_exchange_test
```

The [independent consumer module](../tests/consumer/extension-package/consumer/MODULE.bazel) declares both dependencies. Its [test](../tests/consumer/extension-package/consumer/src/main.rt) checks the selected route when installed, 404 when omitted, unchanged ordinary health responses, unmatched routes and invalid registration. The existing hosted exchange workflow requests the library build and consumer test against the exact PR checkout. When the template or workflow changes (or the changed paths cannot be determined), it also requests the consumer test against the immutable v0.2.0 source commit `e3208adf799efaafacedc46cbd19f555db5da46f`. These tests are functional witnesses, not a proof of every integration behavior or a latency measurement. Proof-enabled checkout and tagged-release results are **pending**. To test a verified extracted tag, supply its absolute source directory with `--override_module="fang=$FANG_SOURCE"` to both commands. Do not report tag or registry compatibility until the exact build and consumer tests pass.

## Package contract and submission

Provide this information in each package's README or linked release metadata before listing it as a supported extension:

- Module name, independent version, SPDX license identifier and source license text; immutable source revision or release tag and archive digest for any distributed archive. Describe who maintains it and where to report security issues privately. Do not publish vulnerability details or secrets in a public issue.
- Exact supported Fang and Rattle source revisions, compiler and Bazel version, platform, direct and transitive dependencies (including sibling overrides and native provider versions), and any additional setup. Say whether the exact independent consumer passed, not only whether source exists.
- Explicit capabilities, limits, ownership, cancellation and error behavior. List every opt-in registration, resource allocation, thread, connection, filesystem access and credential assumption. State which features and protocols are absent. An extension must not require unrelated modules in core Fang or activate itself.
- Proof boundary and exceptions, foreign code or axioms, unproved modules, native/negative/interoperability tests and exact hosted evidence. A compiled or proof-checked component is not a proof of an entire deployed service.
- API stability and migration instructions: enumerate changes to public signatures, documented behavior, pins or configuration in the release notes. Before claiming compatibility after an upgrade, rebuild and retest actual consumers; give replacement guidance for deprecated APIs and an explicit compatibility window if promised.

Submit catalog additions through a reviewable PR with links to the immutable source and metadata. Follow [Fang contribution rules](../CONTRIBUTING.md) for repo-maintained modules. Keep dependencies optional and avoid dynamic loading, auto-installation and registry-triggered execution. New dependencies need maintainer approval. Run the package's own isolated proof-enabled Linux tests and an independent application consumer with the pinned toolchain; verify behavior with the extension disabled and enabled. A runtime change also requires matched disabled/enabled and base/candidate [performance evidence](benchmarks.md#when-to-run-benchmarks). This template changes no core runtime source or dependency graph and makes no numeric overhead claim.

## Source catalog

The following top-level modules live in the Fang repository and are experimental source, provider infrastructure, or probes. The declared module version is read from the current `MODULE.bazel`; it is not evidence of availability in a registry or independent package publication. “Present” only means that a top-level module file exists in the source tree of the published [Fang v0.2.0 tag](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.2.0), not that today's package version or capabilities are included in that tag or that its archive or consumer was reproduced. Use the README at the chosen immutable source revision for real capabilities, pins, evidence and constraints. The [guarantee matrix](GUARANTEES.md) separates historical proof and test scope; this catalog does not endorse all packages for deployment.

| Package source and documentation | Declared module | Source version | v0.2.0 tag module | Classification |
| --- | --- | --- | --- | --- |
| [fang-api-auth](../packages/fang-api-auth/README.md) | `fang_api_auth` | `0.1.0` | Absent | Experimental source |
| [fang-config](../packages/fang-config/README.md) | `fang_config` | `0.1.0` | Absent | Experimental source |
| [fang-crypto](../packages/fang-crypto/README.md) | `fang_crypto` | `0.1.0` | Present | Experimental source |
| [fang-discovery](../packages/fang-discovery/README.md) | `fang_discovery` | `0.1.0` | Absent | Experimental source |
| [fang-files](../packages/fang-files/README.md) | `fang_files` | `0.1.0` | Absent | Experimental source |
| [fang-git-http](../packages/fang-git-http/README.md) | `fang_git_http` | `0.1.0` | Absent | Experimental source |
| [fang-grpc](../packages/fang-grpc/README.md) | `fang_grpc` | `0.1.0` | Present | Experimental source |
| [fang-http-client](../packages/fang-http-client/README.md) | `fang_http_client` | `0.1.0` | Absent | Experimental source |
| [fang-https-openssl](../packages/fang-https-openssl/README.md) | `fang_https_openssl` | `0.1.0` | Present | Experimental source |
| [fang-jobs](../packages/fang-jobs/README.md) | `fang_jobs` | `0.1.0` | Absent | Experimental source |
| [fang-jose](../packages/fang-jose/README.md) | `fang_jose` | `0.1.0` | Absent | Experimental source |
| [fang-mysql](../packages/fang-mysql/README.md) | `fang_mysql` | `0.1.0` | Absent | Experimental source |
| [fang-nats](../packages/fang-nats/README.md) | `fang_nats` | `0.1.0` | Present | Experimental source |
| [fang-openssl-backend](../packages/fang-openssl-backend/README.md) | `fang_openssl_backend` | `0.1.0` | Absent | Provider build module |
| [fang-openssl35](../packages/fang-openssl35/README.md) | `fang_openssl35_probe` | `0.1.0` | Present | Feasibility probe |
| [fang-otel](../packages/fang-otel/README.md) | `fang_otel` | `0.1.0` | Absent | Experimental source |
| [fang-password](../packages/fang-password/README.md) | `fang_password` | `0.1.0` | Absent | Experimental source |
| [fang-postgres-secure](../packages/fang-postgres-secure/README.md) | `fang_postgres_secure` | `0.1.0` | Present | Experimental source |
| [fang-postgres](../packages/fang-postgres/README.md) | `fang_postgres` | `0.1.0` | Present | Experimental source |
| [fang-process-stream](../packages/fang-process-stream/README.md) | `fang_process_stream` | `0.1.0` | Absent | Experimental source |
| [fang-protobuf](../packages/fang-protobuf/README.md) | `fang_protobuf` | `0.1.0` | Present | Experimental source |
| [fang-rabbitmq](../packages/fang-rabbitmq/README.md) | `fang_rabbitmq` | `0.1.0` | Absent | Experimental source |
| [fang-redis](../packages/fang-redis/README.md) | `fang_redis` | `0.1.0` | Present | Experimental source |
| [fang-resilience](../packages/fang-resilience/README.md) | `fang_resilience` | `0.1.0` | Absent | Experimental source |
| [fang-secrets](../packages/fang-secrets/README.md) | `fang_secrets` | `0.1.0` | Absent | Experimental source |
| [fang-session-store-postgres-ops](../packages/fang-session-store-postgres-ops/README.md) | `fang_session_store_postgres_ops` | `0.1.0` | Absent | Experimental source |
| [fang-session-store-postgres](../packages/fang-session-store-postgres/README.md) | `fang_session_store_postgres` | `0.1.0` | Absent | Experimental source |
| [fang-session-store](../packages/fang-session-store/README.md) | `fang_session_store` | `0.1.0` | Absent | Experimental source |
| [fang-session](../packages/fang-session/README.md) | `fang_session` | `0.1.0` | Absent | Experimental source |
| [fang-sha384](../packages/fang-sha384/README.md) | `fang_sha384` | `0.1.0` | Absent | Experimental source |
| [fang-sql](../packages/fang-sql/README.md) | `fang_sql` | `0.1.0` | Absent | Experimental source |
| [fang-sqlite](../packages/fang-sqlite/README.md) | `fang_sqlite` | `0.1.0` | Absent | Experimental source |
| [fang-sqlx-postgres](../packages/fang-sqlx-postgres/README.md) | `fang_sqlx_postgres` | `0.1.0` | Absent | Experimental source |
| [fang-sqlx-profile](../packages/fang-sqlx-profile/README.md) | `fang_sqlx_profile` | `0.1.0` | Absent | Experimental source |
| [fang-sqlx-sqlite](../packages/fang-sqlx-sqlite/README.md) | `fang_sqlx_sqlite` | `0.1.0` | Absent | Experimental source |
| [fang-tls-openssl](../packages/fang-tls-openssl/README.md) | `fang_tls_openssl` | `0.1.0` | Present | Experimental source |
| [fang-uuid-random](../packages/fang-uuid-random/README.md) | `fang_uuid_random` | `0.1.0` | Absent | Experimental source |
| [fang-uuid](../packages/fang-uuid/README.md) | `fang_uuid` | `0.1.0` | Absent | Experimental source |
| [fang-workers](../packages/fang-workers/README.md) | `fang_workers` | `0.1.0` | Absent | Experimental source |
| [rattle-git](../packages/rattle-git/README.md) | `rattle_git` | `0.1.0` | Absent | Experimental source |

The repository also references the external [rattle-process](https://github.com/papaonlegs/rattle-process) project as a [Git submodule](../.gitmodules). It is separately maintained and versioned; consult its own license, exact gitlink revision and evidence before opting in. It is not a Fang release or an implicitly installed dependency. Nested optional targets and tools are documented under their corresponding package or in the [documentation index](README.md).

## Community discovery and publication

The entries above are repository-hosted, not a certified or stable package list. External community entries need the same metadata and clear separate ownership and experimental status. Listing is informational and does not authorize or execute code. The external [awesome-rattle project](https://github.com/mikamika06/awesome-rattle) is a discovery channel, not an official package distributor. The unofficial registry and canonical Fang source releases have separate [installation channels](GETTING_STARTED.md#installation); publication and independent registry resolution are tracked by [#720](https://github.com/hvckfy/Rattle-Fang/issues/720). This source catalog does not submit releases to either service. External entry review, exact tagged consumer evidence and package-specific publication metadata remain open under #392.
