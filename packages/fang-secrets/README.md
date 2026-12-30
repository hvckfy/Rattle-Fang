# fang-secrets

An optional candidate for startup credentials and single-owner binary buffers.
Use the same pinned OpenSSL provider as `fang-tls-openssl`. Loading a file
is an explicit operation. No automatic environment lookup, decoding, key
management or configuration parser runs.

```rust
use fang_secrets::{Error, Length, Newline, Secret};

fn load_key() -> Result<Secret, Error> {
    Secret::read_private("/run/secrets/service_key", Length::Exact(32), Newline::Preserve)
}
```

Borrow through `bytes()`. Drop the owner as soon as possible. Choose
`Length::Exact(n)` or `AtMost(n)`, with n from 1 through 1 MiB. Empty
values fail. Preserve retains NUL and line endings. `StripOneLf` removes
at most one final LF before applying the length policy. CR remains.

`copy_from` leaves the original in caller custody. Use `decode` for direct
initialization. Report the count written or return `Error::Decode` on any
incomplete or excess input. Never silently truncate. The output has room
for one overflow sentinel. The whole allocation, including partially written
bytes and sentinels, goes through the existing cleanse provider on normal
drop. The owner has no debug, clone or resize API. There is no guarantee for
caller copies, compiler temporaries, swapped pages, crash dumps, provider
copies or termination without destructors. Errors contain no input or path.

## Linux file policy

| Source | Required configuration |
| --- | --- |
| Local startup file | Absolute UTF-8 path up to 4,095 bytes, trusted parents, one regular file owned by the effective UID, one link, mode 0400 or 0600 |
| Docker secret | Read-only mount at e.g. `/run/secrets/service_key` with that ownership and mode. A default 0444 mount fails. |
| systemd credential | Supply an explicit absolute path inside the service credential directory, e.g. `/run/credentials/app.service/service_key`. The same checks apply. |
| Symlink projection or hard links | Refused. Provision a private regular file instead. |
| Missing Linux openat2 support, restricted procfs or denied syscall | Fail closed. No fallback reader. |

The new C boundary uses [openat2](https://man7.org/linux/man-pages/man2/openat2.2.html)
with no symlink traversal to pin an inode before opening it for input through
a trusted /proc/self/fd. The descriptor and final path must match the initial
device, inode, ownership, mode, link count, size and change/modification times.
The loader requires EOF at the original size, bounds interrupted retries at 16
and rejects failed closes. Its only output is a count into the caller's
borrowed storage. Zero means failure. The bridge requires separate review.

Use immutable local files and a trusted mount namespace. Metadata sampling
cannot detect every concurrent mutation or guarantee a deadline on storage.
Run during startup, outside request workers. The [secret buffer and Linux file policy job](https://github.com/hvckfy/Rattle-Fang/actions/runs/52776702394/job/163354934528)
passed at `138d5383fe201a5f723e470c9daa3877cbd1a5bf`. It ran
`//:secrets_test`, `//:private_file_test` and the harness import check.
[Issue #770](https://github.com/hvckfy/Rattle-Fang/issues/770) tracks actual
Docker secrets and systemd credentials mounts separately. No application is
switched to this policy.

See the [calibrated heap requests and copy timings](../../benchmarks/optional/secrets.md) for a synthetic 96-byte input.
