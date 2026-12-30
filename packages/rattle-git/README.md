# Read a local bare Git repository

This experimental Bazel module reads a caller-selected bare directory through
system Git. A backup inventory can resolve a branch once, count files and read
the ten most recent commits at the same immutable tip. The
[standalone consumer](consumer/main.rt) uses no HTTP framework, database or
repository naming convention. Neither the module nor its consumer is released
or verified.

## Install from source

Target x86-64 Linux, glibc 2.34 or later and Git 2.43 in `/usr/bin` or
`/bin`. Other Git versions and platforms have no compatibility evidence.
Use Bazel 9.3.1 with the [consumer module](consumer/MODULE.bazel) and
[toolchain setting](consumer/.bazelrc). In another application copy the root
module's overrides and toolchain registration, adjusting the local path.

```starlark
bazel_dep(name = "rattle_git", version = "0.1.0")
local_path_override(module_name = "rattle_git", path = "path/to/packages/rattle-git")
```

Add `@rattle_git//:rattle_git` to the binary. Follow the [consumer target](consumer/BUILD.bazel)
for the libc link, foreign stack and explicit process FFI assumptions.
Rattle is pinned to `3237c1496bb7566637d2bacf51c67d8c984d4e56`.
The [RattleForge read adapter](https://github.com/hvckfy/RattleForge/tree/4619a1422b8c93291a7da035fead59bb277fcddf/forge_git)
defines the comparison workload. Its MIT-licensed process dependency is
[0.1.0](https://github.com/hvckfy/rattle-process/tree/84a64e1be1fd0897bc4f53e2bfee215a895a7823).
The compatibility fixture also targets [upstream 0.2.0](https://github.com/papaonlegs/rattle-process/tree/1d1ea2f641ecc63ecd9c342c7a3858265c6695aa)
at the Fang submodule pin. The external process and Git executable remain
trusted. No end-to-end verification or Git behavior theorem is claimed.

```rust
use rattle_git::{Error, Repository};

fn inventory(path: &str, branch: &str) -> Result<(usize, usize, bool), Error> {
    let repo = Repository::open(path)?;
    let id = repo.resolve(branch)?;
    let page = repo.log(&id, 10)?;
    Ok((repo.tree(&id, "")?.len(), page.commits.len(), page.has_more))
}
```

## Page a captured listing

Use `branch_pages()`, `tag_pages()`, `tree_pages(id, path)` or
`log_pages(commit)` when a listing can exceed one page. Resolve the name
once and keep the returned ID. Each listing owns its rows. The next call
borrows a slice without starting another process or copying records.

```rust
let tip = repo.resolve("main")?;
let mut listing = repo.log_pages(&tip)?;
while listing.remaining() != 0 {
    let page = listing.next_page(25)?;
    println!("{} commits", page.len());
}
```

Paging preserves bytewise refname order, Git tree order and Git's default
reverse chronological log traversal including merged histories. Ref
enumeration captures one Git invocation. Concurrent writers can race that
invocation, so there is no transactional snapshot across refs. Once
captured, even deleted or moved refs cannot change subsequent pages.
New captures are separate snapshots. Keep the listing in memory for the
duration of the traversal. No client-supplied offset or cursor is required.

Each snapshot accepts at most 16,384 rows and 1 MiB of Git output, including
record separators. The first exceeded limit refuses the entire listing.
The page maximum is 100 commits, 1,024 refs or 4,096 children.
Requesting zero or exceeding the maximum fails without advancing.
A final short page consumes the remainder. Later calls return empty slices.
Listing trees and refs starts one process, history starts two including
commit verification. In-memory continuation starts none.

## Compare commits

```rust
let base = repo.resolve("main")?;
let head = repo.resolve("topic")?;
let can_advance = repo.is_ancestor(&base, &head)?;
let comparison = repo.diff(&base, &head, 64 * 1024)?;
for change in &comparison.changes {
    println!("{} {:?}", change.path, change.delta);
}
```

`verify_commit` requires a full ID of the repository's width and
returns the lowercase commit ID. A tag object itself fails this check.
Use `resolve_tag` to peel a named tag first. `is_ancestor` includes
equality. Only Git's predicate exit 1 denotes false. Both comparisons
verify both inputs and use only those immutable objects.

`diff` compares the supplied trees directly. The summary contains up
to 4,096 literal UTF-8 paths in 1 MiB of NUL-delimited numstat output.
It reports `Delta::Binary` according to Git's classification or
`Delta::Lines` with added and removed counts. Unsupported path encodings
fail with `InvalidData`. Summary overflow returns `Limit` or `Truncated`
without partial rows. Renames appear as deletion and addition. External
diff programs, text conversion and color are disabled.

The independent patch budget is 0 through 1 MiB. `Patch::Complete`
contains raw unified diff bytes, potentially non-UTF-8, with Git's notices
for binary differences. It omits binary payloads. `Patch::Truncated`
retains the complete summary and discards all patch bytes. An unchanged
pair produces an empty complete patch even with budget zero.
An ancestry query uses three Git processes and a full diff uses four.

## Ownership and limits

* Choose a trusted, authorized absolute path of at most 4,095 bytes. Keep
  ownership, directory components, repository configuration, object format
  and alternates stable. Opening checks for links in the path, a bare
  repository and SHA-1 or SHA-256 storage. It holds no filesystem lock.
  Metadata checks cannot prevent replacement during a concurrent rename.
  Give the process a trusted Git installation and complete local objects.
* `branches()` and `tags()` each return at most 1,024 sorted short names
  and raw object IDs. `resolve` and `resolve_tag` address literal branch
  and tag names up to 1,024 bytes. Tag resolution peels the captured object
  to a commit. The input profile excludes revision operators, leading
  hyphens, HEAD and @. Unsupported names fail the listing.
* Pass a full nonzero 40- or 64-digit hexadecimal ID of the repository's
  format. The caller checks reachability and visibility before accepting
  user-supplied IDs. A concurrent ref move does not redirect an ID lookup.
  Garbage collection can remove an unreachable object between calls.
* `tree(id, path)` reads at most 4,096 immediate children. Use `""` for the
  root. `blob(id, path)` returns at most 1 MiB of raw bytes, including symlink
  targets. Paths use literal Git components up to 4,095 bytes in total.
  Empty components, NUL, dot and parent components are invalid. Metadata
  must decode as UTF-8. Treat all returned names and messages as untrusted.
* `log(id, count)` accepts 1 through 100. Author timestamps are Unix seconds.
  An extra record determines `has_more`. The 1 MiB limit on each listing
  includes the sentinel. Byte overflow always fails the operation.
* Each child has its own ten-second monotonic deadline. Opening, listing,
  branch resolution, tree and log each start one Git command. Tag peeling
  and successful blob reads use two. The latter checks size before reading.
  Calls own their buffers and share no child. Budget concurrent operations,
  Git CPU, memory and disk separately.
* `Repository::open_with_stop(path, Some(&flag))` borrows a one-way
  `AtomicBool`. Set it to true to cancel. Capture polls in 25 ms slices,
  sends SIGKILL to the private group on cancellation, timeout or I/O error,
  closes the pipe and waits for the child. Filesystem calls, spawn, scheduling,
  cleanup and decoding have no hard wall-time guarantee. Keep child reaping
  under the module's exclusive control.

| Error | Meaning |
| --- | --- |
| InvalidInput, NotBare | Unsupported argument or ordinary working repository |
| Git | Git failure, including a missing ref, path, object or wrong type |
| InvalidData | Unsupported response format, encoding or inconsistent size |
| Limit | Requested count, observed result count or preflight blob size exceeded |
| Truncated | Captured stdout exceeded its byte budget, no partial result |
| Spawn, Io | Child creation, metadata, clock or communication failure |
| Cancelled, Timeout | Observed stop or expired command deadline |
| Cleanup | Group signalling or child reaping failed, inspect the host |

Stderr is discarded. Errors carry no paths or diagnostics. The caller owns
authorization, transport policy, pushes and accounting.

## Linux runner scenarios

From this package directory on an approved Linux runner, supply a pinned
Rattle source checkout and a local RattleForge checkout containing the
comparison commit. Use Python 3.12 and `strace`.

```sh
python3 tests/compatibility.py /path/to/rattle-checkout
python3 bench/compare.py /path/to/RattleForge
```

The [matrix](tests/compatibility.py) queries the ordinary Fang dependency
graph, then builds an isolated consumer per process revision. The
[repositories](tests/repositories.py) cover both hash widths, moved refs,
annotated tags, binary data, missing objects, 103 commits, 1,025 branches,
4,097 tree entries, patch boundaries, invalid encodings, listing overflow,
timeouts and live cancellation. The [comparison](bench/compare.py) runs 200
alternating pairs per operation against each identical two-commit repository.
It measures a fresh consumer process per operation, including the package's
bare-format lookup. Git exec counts come from a separate traced invocation.
CPU includes reaped children, p99 uses elapsed milliseconds and Linux peak RSS
is the largest process high-water mark, not a simultaneous sum. Record Git and
host versions alongside the CSV. No measurements or pass results are available.
