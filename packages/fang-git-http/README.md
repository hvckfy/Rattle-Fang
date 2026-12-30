# Serve a private bare repository over Git Smart HTTP

`fang_git_http` 0.1.0 is a checkout-only experimental module. It mounts Git Smart HTTP discovery, clone, fetch and push on Fang 0.2.0. Its target environment is x86-64 Linux, glibc 2.34+, system Git 2.31+ at `/usr/bin/git` with `git http-backend`, Bazel 9.3.1 and Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`. These versions and HTTP/1.1 over plaintext or authenticated TLS still need hosted verification. Fang's default build has no Git, process or TLS dependency.

Initialize [rattle_process 0.2.0](../../README.md#optional-external-process-library-checkout). Use the same checkout of [fang_process_stream](../fang-process-stream/README.md) and Fang. The consuming Bazel root must provide the four local overrides, Rattle pin and foreign-image toolchain in [MODULE.bazel](MODULE.bazel). Reference `@fang_git_http//:fang_git_http` and account for `rattle_process::ffi::*` on the final executable. Only the test server adds the optional HTTPS package.

## Map names to storage

Create an owner-only directory `/srv/git` and initialize `/srv/git/42.git` as a bare repository. This example exposes read-only loopback access to it at `http://127.0.0.1:8080/team/demo.git`. It allows every local reader. Replace the authorization method before sharing a listener. The [test consumer](tests/fixture.rt) demonstrates write grants and revocation with local-only test controls.

```rattle
#![dialect(Rust)]

use fang::{App, Request, RequestError, ServerConfig};
use fang_git_http::{Access, CONTROL_BYTES, Denial, Limits, Repositories, mount};
use std::time::Duration;

struct Local;

impl Repositories for Local {
    fn resolve(&self, owner: &str, project: &str) -> Result<String, Denial> {
        if owner == "team" && project == "demo" { return Ok("42.git".to_string()); }
        Err(Denial::NotFound)
    }

    fn authorize(&self, _: &Request, _: &str, access: Access) -> Result<String, Denial> {
        match access {
            Access::Read => Ok("local".to_string()),
            Access::Write => Err(Denial::Forbidden),
        }
    }

    fn post_push(&self, _: &str, _: &str, _: &[u8]) -> Result<(), RequestError> { Ok(()) }
}

fn main() -> std::io::Result<()> {
    let mut app = App::new();
    let timeout = Duration::from_secs(60);
    app.configure(ServerConfig {
        response_body_limit: CONTROL_BYTES, write_timeout: timeout, ..ServerConfig::default()
    });
    mount(&mut app, "/srv/git", Local, Limits {
        max_active: 1, max_push_bytes: 16777216, max_download_bytes: 268435456, timeout,
    })?;
    app.run()
}
```

## Application responsibilities

- Serve authenticated traffic over TLS. Validate credentials in `authorize`, using the full request, resolved repository and required `Access`. The library passes only the returned stable actor label to Git. Never return credentials. `Denial::Unauthorized` produces a Basic challenge. Use `Forbidden`, `NotFound` or `Unavailable` for the other failure cases. Resolution runs before authorization, so decide which repository names may be disclosed.
- Supply a stable bare repository basename ending in `.git`. Owner, project, storage stem and actor are 1–128 ASCII bytes starting with a letter or digit. Later bytes may also contain dots, underscores or hyphens. Consecutive dots are rejected. The adapter checks root components and the selected repository directory for links. Use a private absolute root up to 3,800 bytes, no group or other permissions, with trusted ancestors. Keep the directory tree, configuration, object alternates and helpers under service control. Metadata checks cannot prevent concurrent local replacements.
- Enforce account policy and any repository-wide restrictions. Write access allows Git's ordinary receive-pack operations under the repository configuration. Hooks are disabled, and branch-specific policy is outside the adapter. Do not grant writes when policy requires a missing pre-receive decision. Repository configuration must stay stable during a request.
- The adapter resolves and authorizes again after receiving the entire POST and requires the same storage basename and actor before launching Git. A later revocation cannot roll back an already running Git operation. Keep callbacks bounded and release database leases before returning.
- `post_push` receives the raw, bounded Git result after a successful non-probe receive-pack exchange. Its return value never changes the reply. A 200 response may contain per-ref rejection or partial success. Verify actual ref changes independently before recording application activity. There is no per-ref, durable or exactly-once notification guarantee. A backend failure or disconnect can leave a completed update with an unknown client outcome. Reconcile refs before retrying.

## Limits and failure semantics

| Limit | Scope |
| --- | --- |
| 1–64 active slots | Shared by discovery and both RPCs per mount. A streaming draft retains its slot through child cleanup. Excess callers receive 503. |
| 1 byte–1 TiB | Separate required push and download limits. Upload-pack negotiation and buffered control replies have a fixed 8 MiB cap. Set Fang's response body limit to at least 8 MiB. |
| 4 KiB | An input at or below this size uses a prefilled pipe, or null stdin for empty input. Larger bodies require Linux `O_TMPFILE` support on the private root filesystem. Each active upload can consume its full byte limit on disk. Set a filesystem quota. Failure to stage returns 507. |
| 16 KiB | CGI header cap. The adapter accepts Git's content type, status, optional exact length and known cache fields. It discards CGI metadata and reconstructs the HTTP response. |
| Positive through 24 hours | Body and child timeouts apply separately. Fang's idle timeout and total write timeout also apply. Process streams are synchronous and occupy one worker while waiting. Reserve capacity for unrelated routes. |

Only the exact upload-pack and receive-pack service queries are accepted. RPCs require their Git request media type, identity encoding and no query. A single optional `Git-Protocol` header can select version 0, 1 or 2. Adapter-generated responses carry `Cache-Control: private, no-store`. Fang handles malformed, oversized or interrupted bodies directly. No dumb HTTP, HTTP/2 streaming, SSH, Git LFS or shell dispatch is included.

Discovery and receive-pack always use CGI. Only a byte-for-byte default bare Git configuration enables direct stateless upload-pack. Custom configuration, including `http.uploadpack`, uses CGI and validates the prelude before the response head. Both fetch paths share [bounded process streaming](../fang-process-stream/README.md#ownership-and-limits). The process environment is explicit, stderr goes to null, and no credentials are forwarded. After the head, timeout, malformed output, excess bytes or process failure close the transfer without a terminal chunk. A peer lost while a child is silent may only be detected on a later write or deadline.

## Hosted integration and measurement

The [paired Linux harness](bench/README.md) runs fresh mirror clones against
both the pinned reference and this package using the same Git objects and
one Rattle binary. It reports direct upload-pack and CGI separately. Use the
standalone client below for externally provisioned servers or TLS.

The standalone remote Linux targets are `//:fang_git_http`, `//:git_http_test` and `//:git_http_fixture`. With Git, Python 3 and the OpenSSL CLI installed, `python3 tests/integration.py bazel-bin/git_http_fixture` exercises both loopback transports against disposable repositories. Cases include empty and annotated refs, Git protocol negotiation, read-only and revoked access, interrupted requests, failed reporting, broken configuration and an 11 MiB clone through CGI. Test roles and control routes belong only to the fixture.

For [#732](https://github.com/hvckfy/Rattle-Fang/issues/732), provision isolated [RattleForge](https://github.com/hvckfy/RattleForge/tree/4619a1422b8c93291a7da035fead59bb277fcddf/forge_git_http) and adapter servers with identical refs, objects, limits, transports and worker counts. Run `python3 tests/benchmark.py --before PID URL HEALTH_URL GIT_CONFIG --after PID URL HEALTH_URL GIT_CONFIG` with a disposable client configuration for each server and optional `--ca FILE`. Use fresh processes and repeat for default and custom Git configuration. The driver requires matching ref digests and nonempty pack sizes. Throughput counts locally stored pack bytes per clone second. It reports server and waited-child CPU time, server lifetime peak RSS, sampled direct-child RSS and p99 for concurrent small requests. Short-lived children and grandchildren can escape RSS sampling. No performance numbers or transport pass are claimed.
