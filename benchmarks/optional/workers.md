# Worker admission and queue wait

[Hosted run 52791191127, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52791191127)
at [b6f5a32](https://github.com/hvckfy/Rattle-Fang/commit/b6f5a3266b2c4987f995f5ea6fb2111de7e93914)
on Ubuntu 24.04 x86-64, AMD EPYC 9V45.

The [fixture](../../packages/fang-workers/bench/main.rt) uses eight workers
and 32 waiting slots. Each client offers 256 identical jobs. Every job
sleeps one millisecond. Both arms include admission lock retries in wait
time. Each pair of figures gives local FIFO then Fang executor. Numbers are
medians over six alternating pairs. CPU includes process lifetime divided by
completed jobs. P99 measures first offer through handler entry. Throughput
includes drain. The delta is the median paired change in completed jobs per
second. Median peak RSS was 13,508 KiB for both arms in all cases.

| Clients | Load | Completed | Refused | Lock retries | Jobs/s | Paired delta | P99 µs | CPU µs/job |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | steady | 256 / 256 | 0 / 0 | 0 / 0 | 927.75 / 927.97 | 0.04% | 13.21 / 13.24 | 25.79 / 25.69 |
| 4 | steady | 1024 / 1024 | 0 / 0 | 16 / 29.5 | 3706.72 / 3696.05 | -0.46% | 14.82 / 18.74 | 22.91 / 23.62 |
| 16 | steady | 4096 / 4096 | 0 / 0 | 37 / 108.5 | 7522.83 / 7524.51 | 0.09% | 1073.35 / 1071.38 | 14.32 / 14.16 |
| 1 | saturated | 40 / 40 | 216 / 216 | 1 / 1 | 7271.74 / 7297.68 | 0.1% | 4234.18 / 4235.84 | 34.59 / 35.62 |
| 4 | saturated | 40 / 40 | 984 / 984 | 57 / 62 | 7296.35 / 7336.13 | -0.31% | 4242.56 / 4243.75 | 50.58 / 48.15 |
| 16 | saturated | 40 / 40 | 4056 / 4056 | 139 / 295 | 7381.4 / 7267.97 | -1.78% | 4234.4 / 4258.75 | 106.81 / 108.59 |

All steady offers completed. At four clients the executor's median P99
increased from 14.82 µs to 18.74 µs. At 16 saturated clients its throughput
fell in all six pairs and lock retries increased. This short burst typically
completes only 40 jobs. It measures queue saturation and drain. A sustained
saturated workload may behave differently. No HTTP, database or password
processing runs here. The local queue models the Atuin pattern.

[All 72 sample summaries](workers.csv). Per-job waits and runner metadata
are in `measurements-workers-52791191127-1`. The SHA-256 of
`samples.jsonl` is `c5c4bebd44a965932c9bad40e73694f3bc410c586cd6278c8e2b32f1fb3ae770`.
The incomplete earlier run counted contention as capacity refusal and is excluded.
