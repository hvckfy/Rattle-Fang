# Built with Fang

These experimental applications use Fang beyond framework microbenchmarks. Each comparison describes a fixed application workload and environment, not a production-readiness guarantee or a general ranking of web frameworks. The [framework benchmarks](benchmarks.md) and [verification status](STATUS.md) are separate.

## RattleForge

[RattleForge](https://github.com/hvckfy/RattleForge) is a Git forge built with Fang. This comparison uses [RattleForge alpha.11 at `4626d085`](https://github.com/hvckfy/RattleForge/tree/4626d08552f031bf196f7246de24390bccc48e42) and Forgejo 17.0.5. See the [benchmark procedure](https://github.com/hvckfy/RattleForge/blob/4626d08552f031bf196f7246de24390bccc48e42/bench/forgejo/README.md) and [hosted comparison run](https://github.com/hvckfy/RattleForge/actions/runs/52407195635/job/162120817412).

The selected mixed private-repository read/comment workload uses 32 closed-loop clients, small repositories and fresh TLS connections on loopback. Each timed window completes 1,016 authenticated reads and eight issue comments. The runner reported an Intel Xeon 6975P-C, four logical CPUs (two reported cores), with two logical CPUs assigned to the server and two to the client and 2 GiB ceilings. Both servers use the same Git 2.47.3 and SQLite with their own schemas. All 68 pairs across 17 scenarios qualified; the selected timed metrics are medians of four windows per server from four same-run pairs with balanced server order. The idle RSS value is the median of the sampled RSS medians from separate five-second seeded windows. Executable size is a single standalone native Linux amd64 file size for each server.

<!-- figure: rattleforge-showcase -->

| Metric | Unit | RattleForge | Forgejo |
| --- | --- | ---: | ---: |
| Operations/s | ops/s | 442.20 | 56.18 |
| P99 latency | ms | 95.12 | 1,024.40 |
| CPU time per operation | µs/op | 4,161.86 | 34,428.22 |
| Idle process-tree RSS | MiB | 33.99 | 190.95 |
| Peak process-tree RSS | MiB | 148.63 | 658.33 |
| Executable size | MiB | 15.37 | 117.17 |

In this workload, the ratio of the two median throughputs is 7.87×, distinct from the median of the four paired throughput ratios (7.788×). Median P99 latency, server CPU time per operation, and sampled peak process-tree resident memory are lower for RattleForge. This is a finite application comparison; it does not establish peak capacity, feature parity, or a framework-only effect.

CPU time covers the server cgroup, including child Git processes. Process-tree RSS also includes child Git and can count shared pages more than once. Peak RSS is sampled every 50 ms, not an exact maximum; neither idle nor peak RSS is a total system-memory measure. Executable sizes are distinct from compressed container-image sizes; the paired CI did not establish a comparable container-image size, so no image-size comparison is shown here.

## Fang-Atuin

[Fang-Atuin](https://github.com/hvckfy/Fang-Atuin) is an experimental Atuin-compatible server built with Fang. The measurements compare [Fang-Atuin at `8175d6b8`](https://github.com/hvckfy/Fang-Atuin/commit/8175d6b85fea89b1bf7ffd3738139e14b533543a), linked with [Fang at `3ff181b7`](https://github.com/hvckfy/Rattle-Fang/commit/3ff181b7f5d45a7ae5ef292235bf886aa212ddbc) and Rattle `3237c149`, with the [official Atuin v18.29.0 release](https://github.com/atuinsh/atuin/releases/tag/v18.29.0).

The source is local owner-provided trial summaries, not a hosted CI run. The aggregates were independently replayed from the trial summaries; raw latency samples were not independently recomputed. The machine was a Debian 13 KVM guest on an AMD Ryzen 7 5825U, with eight vCPUs split between the server (two), PostgreSQL (five), and client (one). Both used PostgreSQL 17.6 with TLS/SCRAM and pool limit 100. The local report identifies a proof-enabled O3 release build of Fang-Atuin with scoped inserts enabled (a configuration that requires a dedicated database role) and two Tokio workers for Atuin.

There are six paired repeats per workload, balanced server order, four closed-loop clients, 8,192 operations per trial, and reconnects after 64 operations. The 36 trials completed 294,912 operations with zero reported errors. Upload commits one pre-encrypted record; download reads a page of 100 encrypted records; mixed alternates the two operations.

<!-- figure: atuin-showcase-traffic -->

| Workload | Fang-Atuin ops/s | Atuin ops/s | Fang-Atuin P99 ms | Atuin P99 ms |
| --- | ---: | ---: | ---: | ---: |
| Upload | 727.70 | 719.25 | 9.574 | 9.584 |
| Download | 3,736.95 | 2,397.50 | 1.865 | 2.614 |
| Mixed | 1,436.85 | 1,252.20 | 7.645 | 8.130 |

<!-- figure: atuin-showcase-resource -->

| Workload | Fang-Atuin CPU µs/op | Atuin CPU µs/op | Fang-Atuin peak RSS MiB | Atuin peak RSS MiB |
| --- | ---: | ---: | ---: | ---: |
| Upload | 411.40 | 537.10 | 12.32 | 36.50 |
| Download | 432.10 | 727.55 | 14.045 | 37.89 |
| Mixed | 394.30 | 612.20 | 14.11 | 37.83 |

Each cell is a median of trial measurements. P99 is a median of the per-trial P99 values, not a percentile pooled across all requests. Server CPU excludes PostgreSQL, and peak RSS is sampled server-process memory (5 ms interval), not total host memory.

Upload throughput and P99 medians are close. Download has higher throughput and lower P99 in this comparison; mixed also has higher throughput and a lower P99 median. Server CPU time per operation and peak RSS are lower in all six paired repeats for each workload. Tail latency is not uniformly lower across every repeat. The two applications issue different numbers of database statements, so the results include application and database interaction costs, not just HTTP framework overhead.

These are selected record-synchronization workloads, not a full Atuin compatibility, security, capacity, or production-readiness assessment.
