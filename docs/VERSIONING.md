# Versions and compatibility

Fang's first release, [v0.1.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.1.0), is published and independently reproduced, and its API is not stable. This page defines what a Fang version promises, so that every release can be judged against the same rules. The [release milestones](../PLAN.md#release-milestones) record the gates for each version. The policy itself is tracked in [#222](https://github.com/hvckfy/Rattle-Fang/issues/222), which stays open for the changelog and the automated API comparison.

## Version numbers

A Fang version has the form `MAJOR.MINOR.PATCH`. The `module` call in [`MODULE.bazel`](../MODULE.bazel) declares the version of the source, and a release tag is `v` followed by that version, such as `v0.1.0`. The tag points to the reviewed commit on `master` and is never moved, recreated or deleted; see [the release procedure](../CONTRIBUTING.md#reproduce-the-source-release).

Before 1.0:

- A minor version, such as `0.2.0` after `0.1.x`, may break the public API and documented behavior.
- A patch version, such as `0.1.1` after `0.1.0`, is meant to fix defects without breaking code that compiled against the previous patch. Its release notes name any exception, such as a security fix.
- An item can be removed without a deprecation period, so read the release notes of each minor version.
- A minor version may add variants to public enums, such as `Status` and `ApplicationError`, so an exhaustive `match` can stop compiling. A patch version adds none.

**Planned:** 1.0 requires the [v1.0.0 milestone](../PLAN.md#release-milestones): the readiness checks of [#292](https://github.com/hvckfy/Rattle-Fang/issues/292), the Fang Contracts coverage of [#297](https://github.com/hvckfy/Rattle-Fang/issues/297), [#222](https://github.com/hvckfy/Rattle-Fang/issues/222), and explicit maintainer approval of the supported surface. From 1.0, versions follow [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html) for that **supported surface**: the public API that the 1.0 documentation selects and lists as supported. It does not automatically include every export of the crate root, APIs documented as experimental, `fang::testing`, or the independently versioned optional packages, which state their own versioning. Within the supported surface:

- Only a major version may break the API or documented behavior.
- A minor version marks an item deprecated before a later major version removes it.
- Adding a variant to a public enum breaks exhaustive matches, so it needs a major version unless the enum is documented as extensible. An extensible enum's documentation would say so and require a wildcard arm in every `match`; only such an enum could gain variants in a minor version. Fang has no extensible enums yet.
- A change of the pinned Rattle revision or Bazel version that breaks a supported consumer is a breaking change as well, and needs a major version.

## Public API

Before 1.0, the rules above apply to what the root of the `fang` crate exports, with its documented behavior. The 1.0 supported surface will be selected from these:

- application and routing setup: `App`, `BoundApp`, `RouterBuilder`, `RouteGroup`, `Router` and `Route`;
- requests and responses: `Request`, `Response`, `Status`, the body, JSON, form and input types, and `StreamWriter`;
- middleware and errors: `Middleware`, `ContextMiddleware`, `ContextPostMiddleware`, `ContextLayer`, `RequestValues`, `ApplicationError`, `RequestError`, `ErrorHandlers` and their policies;
- servers and policies: `Server`, `ServerConfig`, `ConcurrentConfig`, `Cors`, `ReferrerPolicy`, `TrustedProxies` and the WebSocket types;
- the HTTP status codes, header fields and framing that the [design reference](DESIGN.md) documents for each feature.

The documented guarantees are the behavior above. These are implementation details or defaults that are expressly allowed to vary, and any version may change them:

- the text of error labels, `io::Error` messages, reason phrases and the bodies of fixed error responses;
- timing: polling intervals, scheduling, worker hand-offs and throughput or latency;
- defaults, such as body caps, timeouts, the listen backlog and the number of requests per connection, when an application does not set them;
- anything not exported from the crate root, including module paths of the source files;
- `fang::testing`, which stays unstable.

## Toolchain

Each Fang version builds with one exact Rattle revision and one Bazel version. The revision is the one the [Rattle baseline](STATUS.md#rattle-baseline) records at the tagged commit, and the Bazel version is in [`.bazelversion`](../.bazelversion). Moving to another Rattle revision needs at least a new minor version before 1.0, even when the Fang API stays the same, because a new toolchain can reject code that compiled before. After 1.0, a toolchain change that breaks supported consumers is a breaking change, as above.

## Release artefacts

The canonical release is the GitHub source release: the protected tag, the source archive and the `SHA256SUMS` manifest that the [source release workflow](../.github/workflows/release.yml) builds and reproduces from the tag. It contains no compiler or executable. Publication is the maintainer's release gate, defined in the [release milestones](../PLAN.md#release-milestones): protected tags (verified in #120), a verified candidate on `master` and a reproduced source archive come first. A project that depends on a release can pin the archive by its SHA-256 digest.

Registries are a separate distribution channel. Fang 0.1.0 is listed in the unofficial community Rattle Registry ([source metadata](https://rattle.onle.gs/modules/fang/0.1.0/source.json), added by [registry PR #106](https://github.com/papaonlegs/rattle-registry/pull/106)); the entry points to the GitHub release archive and pins its SHA-256 digest. The registry is maintained outside this repository, is not a prerequisite for a release, and does not change what a version promises. It does not provide Rattle itself: a consumer still pins the Rattle toolchain with a module override at the revision that the release names. [Installation](GETTING_STARTED.md#installation) shows the registry configuration and the toolchain override.

## Upgrading

Pin a release tag or an exact commit, together with the archive digest, and use the Rattle revision and Bazel version that it names. Before 1.0, read the release notes of every minor version you cross and expect to change code. Run your own tests with the new version before you deploy it.

## Planned

- A first publication of a version after `v0.1.0`. The generalized release workflow already requires the tag to match the version in `MODULE.bazel` and writes release notes that name the Rattle revision and Bazel version it checked with, but no later version has been published through it yet; tracked in [#255](https://github.com/hvckfy/Rattle-Fang/issues/255). The published `v0.1.0` notes predate this; read its toolchain from the Rattle baseline at the tagged commit.
- A changelog, with an entry required for each user-visible change.
- An automated comparison of the public API between two versions.
