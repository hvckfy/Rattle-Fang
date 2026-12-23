# Historical HTTP/2 conformance gate

This hosted-only external check exercises Fang's separate cleartext prior-knowledge HTTP/2 listener with untouched [h2spec v2.6.0](https://github.com/summerwind/h2spec/tree/70ac2294010887f48b18e2d64f5cccd48421fad1). The tool targets RFC 7540 (superseded by RFC 9113) and RFC 7541 (HPACK). This is not a universal HTTP/2 conformance claim, a browser or TLS test, or a new Fang runtime dependency. The existing independent raw-wire and curl checks remain separate.

## Reproducible test tool

The [workflow](../../.github/workflows/http2-conformance.yml) checks out the official commit `70ac2294010887f48b18e2d64f5cccd48421fad1`, Git tree `dc35b196680037897ecbd95f0de19940381f6f4f`. The commit is unsigned; the pinned tree and independently recorded [per-file SHA-256 manifest](source.sha256) check all 115 source files, including the original module manifest and checksums. The canonical manifest's SHA-256 is `484465369da79a6345ae11a07a8df0f7d63df3177deb0ced9c63230e01e88565`. No source archive or prebuilt binary checksum is inferred from an unverified download.

Build in the runner's temporary directory with pinned Go 1.26.12, local toolchain selection, no CGO and read-only module mode. The upstream `go.mod` and `go.sum` retain exact hashes; the eight transitive [module versions](modules.txt) are checked against the resolved graph. After the locked module download, the build cannot fetch further modules. No tool or third-party source is included in Fang's normal build targets or distributed release binaries. The tool only contacts the loopback fixture during testing.

h2spec is MIT licensed; the upstream notice accompanies the case descriptions in [UPSTREAM-LICENSE](UPSTREAM-LICENSE). The pinned transitive modules use MIT (color, colorable, isatty), Apache 2.0 (mousetrap, cobra), or BSD-style licenses (pflag, x/net, x/sys). These old versions reproduce the historical suite, not a recommendation to use them in a deployed application.

## Cases, scope and outcome

The [native fixture](../consumer/h2spec_fixture.rt) exposes only GET, HEAD and POST at `/` with a 32,768-byte response representation, exercising the ordinary bounded HTTP/2 path without changing its limits. The [pinned inventory](cases.json) records the exact 147 upstream cases and requirement text, including one strict-only SHOULD case. The [runner](run.py) starts a separate server for each complete default (146 cases) and strict (147 cases) invocation. It does not select or exclude cases. It checks every JUnit case identity, duplicate/missing records, total counts, client and fixture exit status, and preserves raw logs and XML, the per-case result ledger and tool provenance as artifacts even on failure. A failed, missing, skipped or unparseable result is not a passing conformance gate.

RFC 9113 deprecates the RFC 7540 priority mechanism; some historical tests may require a behavior that the current specification no longer requires. Any exception must be evaluated against the precise [RFC 9113](https://www.rfc-editor.org/rfc/rfc9113) and [RFC 7541](https://www.rfc-editor.org/rfc/rfc7541) requirements and documented per exact case, not hidden under a section-wide exclusion. At this stage no exceptions are permitted. Genuine applicable MUST failures remain blockers under #200. The historical suite cannot replace tests for newer HTTP/2 requirements or Fang's additional resource constraints, cooperative stop, trailer and handler behavior.

## Hosted verification

The suite runs only in the [pinned GitHub-hosted workflow](../../.github/workflows/http2-conformance.yml) with the proof-enabled separate consumer. No passing result is claimed until the completed exact-head artifact is reviewed.
