# HTTP/1 results in progress

This directory contains draft reporting tools for one series of GitHub-hosted measurements. Remove the directory before merging the finished documentation. The scripts have yet to be verified against these artifacts.

- [Ordinary runs](runs.json) use [0493c5f6](https://github.com/hvckfy/Rattle-Fang/commit/0493c5f69aac20e65713705246346eb6241037e2). They include the automatic routine run, latency, extended, three rate runs, worker memory and waiting handlers.
- [Separate-core runs](apart.urls) use [4d66fbbd](https://github.com/hvckfy/Rattle-Fang/commit/4d66fbbd91c2432525e75173d8f07b8dca652f25) with `-spin` from [#756](https://github.com/hvckfy/Rattle-Fang/pull/756). Keep them separate from the ordinary series.

## Review the data

Use an authenticated GitHub CLI with read access to Actions artifacts. Work from the repository root on Linux. Start in a fresh directory for each set of attempts to avoid stale cached reports.

```sh
out=$(mktemp -d)
cp benchmarks/native-http-results/*.py benchmarks/native-http-results/runs.json benchmarks/native-http-results/apart.urls "$out/"
python3 -I "$out/collect.py"
python3 -I "$out/apart-collect.py"
python3 -I "$out/tables.py"
python3 -I benchmarks/apart.py pool --output "$out/pool.md" "$out"/apart-*.json
```

Check each workflow conclusion, attempt, commit, matrix, request count and client version. Inspect `flags.md` for client limits and missed rates. The raw rate tables include flagged samples. The paired split comparison excludes a pair when either sample is flagged.

Read the control verdicts in `pool.md` for each CPU layout before reporting separate-core results. Write a reviewed summary with links to the runs in `$out/apart.md`. Describe any failed controls and withhold the corresponding rankings. Keep the wakeup investigation in [#757](https://github.com/hvckfy/Rattle-Fang/issues/757) separate.

## Finish the documentation

Once all reports are complete, run `python3 -I "$out/draft.py"` from the repository root. It reads committed Markdown at HEAD and writes proposed `new-*.md` files in the temporary directory. Review every claim, link and table against the artifacts and preserve concurrent edits.

In [figures.mjs](../../site/scripts/figures.mjs), register the entries of `nativeHttpFigures` in `figures` when their source tables are ready. Replace the old `memory` and `client` entries and add `latency`. Keep each marker unique. Run the [site checks](../../site/README.md#build) on hosted Linux and inspect the generated figures.
