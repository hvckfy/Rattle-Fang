# Paired rattle-git revisions

Use the [standard comparison](../README.md#collect-paired-measurements)
for Forge versus the package. For a package change, run the following
on one approved Linux runner with Python 3.12, Git, strace, Bazel and
the pinned Rattle setup. Start at the Fang repository root with both
commits fetched. `FORGE` must point to a local RattleForge checkout
containing `4619a1422b8c93291a7da035fead59bb277fcddf`. Set `BASE_REVISION`
to the pinned value in [compare.py](compare.py).

```sh
python3 -IB packages/rattle-git/bench/test_bench_report.py
python3 -IB packages/rattle-git/bench/compare.py "$FORGE" \
  --base-revision "$BASE_REVISION" \
  --rounds 2 --samples 100 --raw pairs.csv --raw-json pairs.json \
  > summary.csv 2> build-and-metadata.log
```

The only accepted baseline includes the extended fixture oracle. Both
optimized executables use its consumer, reader and build files, the
same linked Forge module and the same process dependency. The optional
`--process` override applies to both. The package source trees come from
the baseline (`before`) and committed Fang HEAD (`after`) in separate
temporary workspaces. Both executables invoke only the package adapter.
The run rejects changes in the package build files, identical source trees
or identical executable digests.

Both images first run every extended fixture check for SHA-1 and SHA-256,
including the untimed Git execution counts. The timed subset covers
`log-pages`, `diff`, `edit`, `ff`, `merge` and the `tree` control. Each pair
uses the same fixture, with a fresh copy for each write. Starting order
alternates by pair and round. The consumer prints one integer to an
anonymous memory file during timing. The harness checks that integer
after exit and independently verifies resulting refs, parents and trees
for writes. Only successful runs with both formats complete are usable.

The defaults yield 4,800 raw samples and 48 summary rows. The CSV
`implementation` column identifies the revision arm. The `base` and `tip`
columns identify fixture commits. Keep the stderr metadata or optional
schema-2 JSON with the CSVs for the exact revision and executable digests.
Without `--base-revision`, the original Forge/package comparison still
writes schema-1 JSON. Compare paired elapsed times by format, operation
and round within this run. Timing includes process startup and repository
open with potentially warm filesystem caches. A faster synthetic operation
alone does not establish a service speedup.
