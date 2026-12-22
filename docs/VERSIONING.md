# Versions and compatibility

Fang's first release, [v0.1.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.1.0), is published and independently reproduced, and its API is not stable. This page defines what a Fang version promises, so that every release can be judged against the same rules. The [project plan](../PLAN.md#phase-5-examples-guides-and-release) records the release gates.

## Version numbers

A Fang version has the form `MAJOR.MINOR.PATCH`. The `module` call in [`MODULE.bazel`](../MODULE.bazel) declares the version of the source, and a release tag is `v` followed by that version, such as `v0.1.0`. The tag points to the reviewed commit on `master` and is never moved, recreated or deleted; see [the release procedure](../CONTRIBUTING.md#reproduce-the-source-release).

Before 1.0:

- A minor version, such as `0.2.0` after `0.1.x`, may break the public API and documented behavior.
- A patch version, such as `0.1.1` after `0.1.0`, is meant to fix defects without breaking code that compiled against the previous patch. Its release notes name any exception, such as a security fix.
- An item can be removed without a deprecation period, so read the release notes of each minor version.
- A minor version may add variants to public enums, such as `Status` and `ApplicationError`, so an exhaustive `match` can stop compiling. A patch version adds none.

**Planned:** from 1.0, versions follow [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html). Only a major version may break the public API. A minor version marks an item deprecated before a later major version removes it. Adding a variant to a public enum breaks exhaustive matches, so it needs a major version unless the enum is documented as extensible. An extensible enum's documentation would say so and require a wildcard arm in every `match`; only such an enum could gain variants in a minor version. Fang has no extensible enums yet. This policy takes effect only when the roadmap declares the API stable.

## Public API

The public API is what the root of the `fang` crate exports, with its documented behavior:

- application and routing setup: `App`, `BoundApp`, `RouterBuilder`, `RouteGroup`, `Router` and `Route`;
- requests and responses: `Request`, `Response`, `Status`, the body, JSON, form and input types, and `StreamWriter`;
- middleware and errors: `Middleware`, `ContextMiddleware`, `ContextPostMiddleware`, `ContextLayer`, `RequestValues`, `ApplicationError`, `RequestError`, `ErrorHandlers` and their policies;
- servers and policies: `Server`, `ServerConfig`, `ConcurrentConfig`, `Cors`, `ReferrerPolicy`, `TrustedProxies` and the WebSocket types;
- the HTTP status codes, header fields and framing that the [design reference](DESIGN.md) documents for each feature.

These are not covered, and any version may change them:

- the text of error labels, `io::Error` messages, reason phrases and the bodies of fixed error responses;
- timing: polling intervals, scheduling, worker hand-offs and throughput or latency;
- defaults, such as body caps, timeouts, the listen backlog and the number of requests per connection, when an application does not set them;
- anything not exported from the crate root, including module paths of the source files;
- `fang::testing`, which stays unstable.

## Toolchain

Each Fang version builds with one exact Rattle revision and one Bazel version. The revision is the one the [Rattle baseline](STATUS.md#rattle-baseline) records at the tagged commit, and the Bazel version is in [`.bazelversion`](../.bazelversion). Moving to another Rattle revision needs at least a new minor version before 1.0, even when the Fang API stays the same, because a new toolchain can reject code that compiled before.

## Release artefacts

A release publishes the source archive and the `SHA256SUMS` manifest that the [source release workflow](../.github/workflows/release.yml) builds and reproduces from the tag. It publishes no compiler, executable or registry module. Publication is the maintainer's release gate, defined in [the plan](../PLAN.md#phase-5-examples-guides-and-release): protected tags (verified in #120), a verified candidate on `master` and a reproduced source archive come first. A project that depends on a release can pin the archive by its SHA-256 digest; there is no package manager for Rattle.

## Upgrading

Pin a release tag or an exact commit, together with the archive digest, and use the Rattle revision and Bazel version that it names. Before 1.0, read the release notes of every minor version you cross and expect to change code. Run your own tests with the new version before you deploy it.

## Planned

- The release notes name the exact Rattle revision and Bazel version. Until then, read them from the Rattle baseline at the tagged commit.
- A first publication of a version after `v0.1.0` through the generalized release workflow, which checks the tag against the version in `MODULE.bazel`; tracked in #255.
- A changelog, with an entry required for each user-visible change.
- An automated comparison of the public API between two versions.
