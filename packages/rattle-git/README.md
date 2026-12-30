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
authorization, transport policy, pushes and accounting. Future comparisons
should take two immutable IDs. Edits and atomic updates require separate
write APIs with expected old IDs and explicit uncertain-outcome handling.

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
annotated tags, binary data, missing objects, exact and excessive limits,
timeouts and live cancellation. The [comparison](bench/compare.py) runs 200
alternating pairs per operation against each identical two-commit repository.
It measures a fresh consumer process per operation, including the package's
bare-format lookup. This is not a cold filesystem cache or a repeated-read
session. Git exec counts come from a separate traced invocation that checks
all six immediate tree records (mode, kind, object ID and name), both history
records (object ID, author, timestamp and subject), and every byte of the
one-MiB zero blob against the synthetic fixture. The package's history also
must have no extra page. The forge adapter has no equivalent page flag.
These finite checks do not establish parity for arbitrary repositories.

The timed consumer now checks the optional fixture-mode argument in both
arms. Compare results only within the same harness revision, not directly
against earlier cold measurements. The original CSV summary remains unchanged.
To retain both raw measurements
and their alternating execution order for every pair, add an explicit new
report path (an existing file is never replaced):

```sh
python3 bench/compare.py /path/to/RattleForge --raw-json /path/to/paired.json
```

The JSON includes the immutable tip, object format, operation, fixture
parity, untimed Git exec counts, raw wall/CPU/RSS values and the same summary
statistics. It is written after a completed series, not a resumable journal.
Wall time includes fresh process startup, open/read and exit observation.
CPU is user plus system time reported by wait4 for the consumer, including
reaped children as accounted by Linux; peak RSS is its reported high-water,
not a simultaneous process-tree sum. Record Git and host versions alongside
the report. A later repeated-read cell must share one opened Repository on
the package side, invoke the existing stateless forge API per read in the
same fresh process, report the initial open cost separately, and never pool
that cell with these fresh-process measurements. No measurements or pass
results are claimed for this source update.
