# PostgreSQL transaction cost

[Hosted run 52787448966, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52787448966) on [c9e20a2](https://github.com/hvckfy/Rattle-Fang/commit/c9e20a2c6ed7a50b2e2e138590abf296cc0a2357).
Only the successful PostgreSQL job supplies these results. The [fixture](../../packages/fang-postgres/tests/transaction_bench.rt)
ran on one Ubuntu 24.04 x86-64 VM with an AMD EPYC 7763 and a disposable
PostgreSQL 17.6 container. [Runner and database configuration](run.sh).
The two arms use the same optimized binary and the same SQL.
Direct executes the transaction commands explicitly. Managed uses the lease helper.
Each process opens all leases in waves, discards the first wave, then measures
1,000 transactions serially. A pool of 100 exercises 100 connections with
one active client. Single inserts one row, batch inserts 100, mixed adds
a read before one insert.

## Paired observations

Each cell gives the direct then managed median across six alternating pairs.
The delta is the median of the six within-pair throughput changes. Wins count
pairs with higher managed throughput. E/R/H counts exchanges, resets and cache
hits per transaction. These matched within every pair. P99 is the median
of per-process 99th percentiles. CPU includes process startup, setup,
checkout, warmup and cleanup, excludes PostgreSQL and divides by measured
operations. Throughput uses summed operation times. RSS is client peak memory.

| Pool | Policy | Work | E/R/H | Tx/s | Paired delta | Wins | P99 µs | CPU µs/tx | RSS KiB |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | scoped | batch | 3/0/0 | 648.82 / 641.86 | -1.28% | 2/6 | 3120.38 / 3409.07 | 684.68 / 684.36 | 13088 / 13088 |
| 1 | scoped | mixed | 4/0/1 | 1454.38 / 1456.22 | -1.05% | 2/6 | 1086.23 / 1019.01 | 155.25 / 155.88 | 13088 / 13088 |
| 1 | scoped | single | 3/0/0 | 1804.56 / 1836.71 | 2.07% | 4/6 | 807.06 / 751.88 | 115.07 / 115.2 | 13088 / 13088 |
| 1 | strict | batch | 4/1/0 | 595.21 / 595.85 | 0.29% | 4/6 | 3521.62 / 3066.33 | 725.68 / 720.14 | 13088 / 13088 |
| 1 | strict | mixed | 5/1/0 | 1203.27 / 1200.37 | -1.12% | 3/6 | 1148.67 / 1267.17 | 189.83 / 197.2 | 13088 / 13088 |
| 1 | strict | single | 4/1/0 | 1487.05 / 1472.05 | -1.96% | 2/6 | 918.07 / 916.2 | 148.1 / 152.75 | 13088 / 13088 |
| 100 | scoped | batch | 3/0/0 | 619.29 / 619.49 | 0.42% | 4/6 | 3353.18 / 3211.77 | 775.18 / 769.28 | 13152 / 13152 |
| 100 | scoped | mixed | 4/0/1 | 1314.69 / 1333.44 | 0.62% | 3/6 | 1294.29 / 1261.92 | 193.21 / 192.23 | 13152 / 13152 |
| 100 | scoped | single | 3/0/0 | 1624.95 / 1622.02 | -0.08% | 3/6 | 957.46 / 1021.81 | 146.84 / 146.56 | 13152 / 13152 |
| 100 | strict | batch | 4/1/0 | 561.03 / 570.89 | 0.68% | 4/6 | 3783.51 / 3418.09 | 816.96 / 812.89 | 13152 / 13152 |
| 100 | strict | mixed | 5/1/0 | 1123.05 / 1111.11 | -1.64% | 1/6 | 1123.8 / 1235.61 | 223.44 / 229.72 | 13152 / 13152 |
| 100 | strict | single | 4/1/0 | 1302.13 / 1316.83 | 0.88% | 5/6 | 1084.18 / 1048.76 | 183.03 / 188.29 | 13152 / 13152 |

All 144,000 timed transactions completed. The paired throughput effect
ranges from −1.96% to +2.07%. Neither API consistently wins across these
workloads. Strict resets connections after each transaction. The scoped
policy saves one exchange for these predeclared operations. Changing policy
has different reuse requirements and does not measure the helper's overhead.

[All 144 sample summaries](postgres.csv) retain the original pairing.
The artifact `measurements-postgres-52787448966-1` contains per-transaction
latencies, runner inputs and binary hash. SHA-256 of `samples.jsonl` is
`024e7ee9361f8923b01349b3855d2c2f9ce5b9b1295b8a709694bc79b1690ae3`.
Hosted artifacts expire after 30 days.
