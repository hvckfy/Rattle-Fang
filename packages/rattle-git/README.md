# Read and update a local bare Git repository

This experimental Bazel module accesses a caller-selected bare directory through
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
Each successful listing starts one process. A history capture compares
the first returned commit with the requested ID. A failed capture can
run a second command to distinguish an invalid tip from a listing error.
In-memory continuation starts no processes.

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
for binary differences. It omits binary payloads. When the patch exceeds
its budget, `diff` retains the complete summary and returns
`Patch::Truncated` without any patch bytes. An unchanged
pair produces an empty complete patch even with budget zero.
An ancestry query and an ordinary full diff each use two Git processes
after opening. One command resolves both commit expressions, preserving
order and checking each full ID against the caller's input. The diff
command returns NUL-delimited numstat records and the raw patch together.
The combined capture permits at most 1 MiB plus one section separator and
the patch budget. On overflow a separate bounded numstat query must succeed
before the caller receives a truncated-patch result.

For a single comparison with known commit IDs, call
`Repository::diff_at(path, None, &base, &head, 64 * 1024)?` directly.
Pass `Some(&stop)` to cancel during either command. The first Git process
reports bare status, storage format and both commit IDs. The second runs
the same bounded diff as above. This saves one process on the ordinary
path compared with opening a repository for one diff. Nothing is cached.
The directory must remain stable throughout the call. A malformed pair,
unresolved commit or excessive budget can require separate checks to
preserve the error order of `open_with_stop` followed by `diff`.

When callers need only unified diff bytes, use
`Repository::patch_at(path, None, &base, &head, 64 * 1024)?`. It shares
the opening, cancellation and commit checks with `diff_at`. The second
command requests only the patch and caps capture at the supplied budget
(0 through 1 MiB). Exactly fitting bytes yield `Patch::Complete`.
Overflow yields `Patch::Truncated` with no prefix or follow-up command.
This result indicates a capture limit and does not guarantee Git finished
generating the patch. Commit lookup and process errors propagate separately.
No path list is requested, so summary row limits and UTF-8 path checks
apply only to `diff` and `diff_at`. Treat patch bytes as opaque.

`archive_zip(commit)` verifies the immutable commit and returns up to
8 MiB of ZIP bytes under `source-<first eight hex digits>/`. Git applies
its archive attributes. Overflow yields `Truncated` with no partial ZIP.
The adapter never extracts files. Treat member names, contents and
symlinks as untrusted. Enforce separate limits on decompressed size.

## Publish a reviewed change

The [write fixture](consumer/writes.rt) uses explicit signatures, a reviewed
object ID and binary payloads. Supply a trusted existing parent directory.
`init_bare` reserves a new private leaf directory (mode 0700), sets the
initial branch and disables template copying. It refuses to reuse even
an empty directory. Initialization failure attempts to remove only that
new leaf. Keep exclusive ownership until the call returns.

```rust
use rattle_git::{CommitInfo, Edit, MergeMode, ObjectFormat, Repository, Signature, Target, Tip};

let repo = Repository::init_bare(path, "main", ObjectFormat::Sha256, None)?;
let author = Signature { name: "Author", email: "author@example.invalid", unix_seconds: 1700000000 };
let reviewer = Signature { name: "Reviewer", email: "reviewer@example.invalid", unix_seconds: 1700000001 };
let info = CommitInfo { author, committer: reviewer, message: "Add payload" };
let base = repo.edit("main", None, &[], &info)?;
repo.create_ref(Target::Branch("topic"), &base, reviewer)?;
let edit = Edit::Create { path: "data/input", data: b"\0\xff" };
let head = repo.edit("topic", Some(&base), &[edit], &info)?;
let main = Tip { branch: "main", oid: &base };
let topic = Tip { branch: "topic", oid: &head };
let merged = repo.merge(main, topic, MergeMode::FastForward, &info)?;
repo.create_ref(Target::Tag("release"), &merged, reviewer)?;
repo.delete_ref(Target::Branch("topic"), &head, reviewer)?;
```

* Choose `ObjectFormat::Sha1` or `Sha256`. Each signature field accepts
  1–256 UTF-8 bytes without edge whitespace, angle brackets or ASCII
  controls. Email must contain @ and no spaces. Git receives UTC seconds
  in 0–4,294,967,295. Supply a nonblank message of at most 4,096 UTF-8
  bytes without NUL. Git applies its normal identity and message formatting.
* `create_ref` requires absence and creates a branch or lightweight tag
  at a verified commit. `delete_ref` requires the exact current object ID.
  Use the raw listing ID for an annotated tag. Use direct refs only and
  exclude concurrent conversions to or from symbolic refs.
* `edit` takes `None` for an absent branch and an empty starting tree.
  An empty edit list is allowed only then. `Some(expected)` requires that
  exact parent. `Create` adds a 100644 file and any missing directories.
  `Replace` preserves mode 100644 or 100755. `Delete` removes a regular
  file and prunes empty parents. File bytes pass unchanged through
  `hash-object --no-filters`. Existing symlinks and submodules cannot
  be edited or traversed.
* Edit up to 16 distinct paths in order, at most 16 components per path
  and 32 components in total. The combined new data budget is 1 MiB.
  In addition to ordinary path limits, edits reject ASCII controls,
  backslashes, case-insensitive .git components and trailing spaces or dots.
  Each visited directory must roundtrip through Git's tree format and
  meet the ordinary UTF-8, 4,096-entry and 1 MiB limits before and after
  editing. Cumulative directory reads are capped at 4 MiB.
* `FastForward` requires strict ancestry. `MergeCommit` uses Git's
  `merge-tree --write-tree` and creates a two-parent commit with the
  destination first. The merge output budget is 1 MiB, including conflict
  records. Already integrated tips are refused. Both modes check both
  original IDs under Git's ref locks and update only the destination.
  The merge preflight reads the two full ref names, direct flags, object
  types and IDs together. Only two exact direct commit matches qualify.
  Other listings take the ordered object and ref checks. The final
  transaction compares both IDs even on the fast path. Keep branch refs
  direct throughout the operation, including for concurrent writers.

### Recover from write failures

All paths prepare immutable objects before one explicit
`update-ref --no-deref --stdin -z` transaction. No temporary index,
checkout or application staging file is created. Preparation or rejection
can leave unreachable objects for normal Git garbage collection.

| Write result | Caller action |
| --- | --- |
| Success | Record the returned ID for edits and merges. Refs changed only as requested. |
| `WriteError::Stale` | Refresh both reviewed tips or the absence condition. This operation published nothing. |
| `WriteError::Conflict` | Resolve a file precondition, unchanged tree, incompatible ancestry or merge conflict before another attempt. The target did not move through this call. |
| `WriteError::Failure(error)` | Input, process, storage or capture failure before publication. No update was accepted. |
| `WriteError::Unconfirmed(error)` | A publication lost its acknowledgement. Reconcile against the repository and audit trail before taking further action. Never retry blindly. |

Cancellation applies during preparation and until the final transaction
starts. After that point the adapter waits for Git's acknowledgement under
the same ten-second command deadline. A late stop cannot turn a confirmed
commit into a cancellation. A signal, timeout or lost acknowledgement
during publication can leave the outcome unknown. A killed Git process
may leave Git-owned temporary or lock files. The adapter never removes
another writer's lock. Inspect ownership before manual recovery.

The caller enforces permissions, visibility, default-branch and tag rules,
branch protection, identity selection, CI triggers and coordination with
application transactions. Never rely on this API to authorize a commit.
Use trusted Git configuration without external merge drivers, filters,
lazy fetching or untrusted alternates. Resource-limit Git and its object
database separately. Capture limits bound adapter buffers, not Git's
internal work on compressed objects.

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
timeout 30m python3 bench/compare.py /path/to/RattleForge --raw pairs.csv > summary.csv
```

The [matrix](tests/compatibility.py) queries the ordinary Fang dependency
graph, then builds an isolated consumer per process revision. The
[repositories](tests/repositories.py) cover both hash widths, moved refs,
annotated tags, binary data, missing objects, 103 commits, 1,025 branches,
4,097 tree entries, patch boundaries, invalid encodings, listing overflow,
timeouts and live cancellation. Separate Git numstat and patch queries
check `diff_at` and `patch_at` byte for byte in both directions and on
equal IDs. Patch-only cases include non-UTF-8 text, an exact 1 MiB patch,
one byte over that limit and a missing blob behind a valid commit.
The same fixture creates new bare repositories,
checks object integrity independently, races two writers, holds a competing
lock, rejects stale deletes, preserves binary edits and exercises both merge
modes and content conflicts.

### Collect paired measurements

The [comparison](bench/compare.py) builds both adapters in one optimized
consumer with the same Git and process revision. By default it uses the
RattleForge process pin. To repeat with an existing checkout, pass
`--process /absolute/path/to/rattle-process` at either supported revision.
Set `RATTLE_WORKSPACE` to the pinned checkout's rattle directory to use its
local Bazel module. Run the [report tests](bench/test_bench_report.py)
and choose new output paths for every measurement.

```sh
python3 -IB bench/test_bench_report.py
python3 -IB bench/compare.py /path/to/RattleForge --raw-json reads.json > reads.csv
python3 -IB bench/compare.py /path/to/RattleForge --raw pairs.csv \
  --rounds 2 --samples 100 --raw-json extended.json > summary.csv
```

Without `--raw`, the compact comparison runs 200 alternating pairs for
tree, history and the one-MiB blob in each two-commit repository. It keeps
the original compact CSV summary. With `--raw`, the extended matrix adds
paged tree and history traversal, branches, ZIP, diff, patch, single text edit,
fast-forward and clean two-parent merge. Its defaults remain two rounds
of 100 pairs for both object formats. The raw CSV records zero-based
round, pair and position with the implementation, refs and resource values.
The extended summary includes median and population standard deviation
of elapsed milliseconds. Paged rows compare consuming the entire listing
in small slices with the application's single listing. The package
verifies IDs in both comparison cases. Only `diff` computes a per-file
summary. The `patch` case requests the patch alone. RattleForge
checks visibility for archives. The benchmark authorizes the same fixture
objects in advance.

Both modes accept `--raw-json`. The report retains the immutable tip, object
format, operation, fixture parity, untimed Git exec counts, both raw samples
and their actual order per one-based pair, and the same summary statistics.
Extended cells also carry the base ID and zero-based round. JSON is written
after the complete run. The raw CSV can contain partial results on failure.
Neither option overwrites an existing file.

Before timing either format, separate traced invocations compare all six
immediate tree entries (mode, kind, object ID and name), both history
records (object ID, author, timestamp and subject) and every byte of the
one-MiB zero blob with the [synthetic oracle](bench/bench_report.py).
The ordinary package history must have no next page. The forge API has
no equivalent flag. Extended checks verify the same rows through the page
APIs, exact branch names and IDs, and ZIP and patch bytes against direct
Git output. Each writer receives a fresh copy. Independent checks inspect
the resulting trees and parent IDs because edit identities differ. Setup,
validation and cleanup run outside the measured interval. These checks cover
only this synthetic fixture. Failed commands abort the run.

Wall time includes fresh process startup, the operation, exit observation
and the package's bare-format lookup. CPU includes user and system time
reported by Linux wait4, including reaped children. Peak RSS is the reported
high-water mark without a simultaneous process-tree sum. Both summaries
use nearest-rank p99 in elapsed milliseconds. Keep stderr metadata, raw
pairs and summary CSV together. Compare only within this harness revision.
The consumer now checks the optional fixture-mode argument in both arms.
The OS filesystem cache can remain warm. A repeated-read comparison would
need a separate cell with a shared open Repository, the stateless forge API
in the same fresh process and opening cost reported separately. Standalone
results exclude Smart HTTP, network transfers and application services.
See the [cold process measurements](../../benchmarks/optional/git.md) for the initial fixture.
