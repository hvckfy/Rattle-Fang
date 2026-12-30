# Git process costs on Debian

Use the [run inventory](runs.csv) for the exact Git trees. The two
comparisons use a Debian 13 x86-64 VM with eight logical CPUs on an AMD
Ryzen 7 5825U, Linux 6.12.121, Git 2.47.3, CPython 3.13.5, Bazel 9.3.1,
Rattle at the inventory pin and the same rattle-process fork at
`84a64e1be1fd0897bc4f53e2bfee215a895a7823`. These local results are
separate from the [hosted measurements](git.md).

The [driver](../../packages/rattle-git/bench/compare.py) runs two rounds
of 100 alternating pairs on each of SHA-1 and SHA-256. A fresh optimized
consumer opens the repository on every invocation. Synthetic repositories
are small and the filesystem cache is warm. Both arms use the same objects.
Each write starts with a fresh copy. Setup and verification of the resulting
tree and parents fall outside the timer. Untimed checks include byte and
object comparisons. Git exec counts come from separate traced invocations.

The tables report the median of the four cell medians and the median
of their four nearest-rank p99s, in milliseconds. Delta spans the four
within-cell median ratios (second arm divided by first, minus one).
The CSV files also contain CPU time per invocation, population SD and
the peak RSS reported by wait4. That peak can include the launcher's
inherited memory and does not isolate package memory. Tail estimates
with 100 observations per cell are sensitive to individual stalls.

## Package revisions

The [48 summaries](git-cost.csv) cover 4,800 timed calls. Both builds
use the same pre-change consumer, manifests, compiler and reference code.
Only the package sources differ. The successful path batches resolution
of immutable commits, combines the patch and change summary, and reads
both direct refs together. Updating references still uses the guarded
transaction. Oversized diffs, ambiguous refs and invalid IDs can require
separate calls.

| Operation | Git execs before / after | Before | After | Delta % | Before p99 | After p99 |
| --- | --- | --- | --- | --- | --- | --- |
| tree | 2 / 2 | 3.55 | 3.59 | -0.83 to 1.27 | 4.50 | 4.62 |
| log-pages | 3 / 2 | 4.98 | 3.64 | -27.16 to -25.79 | 5.45 | 3.96 |
| diff | 5 / 3 | 12.25 | 8.73 | -29.61 to -28.58 | 14.73 | 10.45 |
| edit | 13 / 10 | 18.71 | 15.06 | -19.79 to -19.28 | 22.44 | 18.20 |
| ff | 14 / 6 | 19.39 | 9.49 | -51.25 to -50.84 | 31.45 | 19.98 |
| merge | 15 / 8 | 21.48 | 12.99 | -39.98 to -39.43 | 24.96 | 14.94 |

The unchanged tree operation is the control. Every changed operation
uses fewer Git processes and has a lower median in all four cells.
This result covers cold consumer launches. A long-lived application
that reuses a repository handle has a different cost profile.

## RattleForge and the updated package

The [88 summaries](git-forge.csv) cover 8,800 timed calls. RattleForge at
`4619a1422b8c93291a7da035fead59bb277fcddf` and the package share one
consumer executable and the same process library. The adapter opens a
bare repository for each package call. The reference already has the path.
The paged calls drain the result. The package checks both commit IDs and
provides a structured summary alongside a patch. Its merge operations also
check both expected tips.

| Operation | Git execs Forge / package | Forge | Package | Delta % | Forge p99 | Package p99 |
| --- | --- | --- | --- | --- | --- | --- |
| tree | 1 / 2 | 2.25 | 3.43 | 51.76 to 53.99 | 2.60 | 3.83 |
| tree-pages | 1 / 2 | 2.29 | 3.48 | 51.62 to 54.34 | 2.81 | 3.95 |
| log | 1 / 2 | 2.42 | 3.61 | 47.19 to 51.23 | 3.09 | 4.17 |
| log-pages | 1 / 2 | 2.41 | 3.62 | 47.68 to 51.85 | 2.79 | 4.00 |
| refs | 1 / 2 | 2.17 | 3.37 | 52.19 to 56.03 | 2.75 | 4.03 |
| blob | 2 / 3 | 4.74 | 5.94 | 24.04 to 26.73 | 5.60 | 6.77 |
| zip | 3 / 3 | 15.50 | 15.10 | -3.43 to -1.74 | 17.11 | 17.75 |
| diff | 2 / 3 | 5.90 | 8.65 | 46.24 to 47.52 | 7.41 | 11.26 |
| edit | 11 / 10 | 16.31 | 14.93 | -8.87 to -8.17 | 18.31 | 16.90 |
| ff | 4 / 6 | 7.00 | 9.42 | 34.16 to 34.93 | 8.95 | 11.23 |
| merge | 8 / 8 | 13.03 | 12.91 | -1.17 to -0.43 | 14.88 | 14.91 |

The workloads exclude the HTTP service, database, authorization and CI.
Comparing absolute times across the hosted Ubuntu and Debian runs would
mix different processors, operating systems and Git versions.
