# #565 fixed-rate RSS load-scaling research (not a merge candidate)

This independent hosted-only branch derives from the exact published #531
stock comparison research commit `83b280238c14337cd93eb4be74496e44f9e00865`,
tree `05394a16ed575c312c56698cdbafb54121a4579d`, run
[51953036072](https://github.com/hvckfy/Rattle-Fang/actions/runs/51953036072).
The previous 128-client 1k/4k cohort is **separate** and is never pooled,
ranked across hardware, linearly extrapolated, or reused as a measured row.
This new study asks whether a **within-cohort** memory crossover exists,
not whether a growing number of requests necessarily grows resident
memory, and not whether extra instructions cause RSS.

## Exact images and matched work

Fresh strict O3 proof/no-fallback/no-declared-ledger Fang builds, and
original locked stock Axum 0.8.9/Tokio 1.54.2/Rust 1.100.1, must reproduce
the actual previous images byte-for-byte, as must the exact common
Go1.26.12 200us precision client from that run:

| Image | Bytes | SHA-256 |
| --- | ---: | --- |
| Legacy Fang `fc496a7f169ca639ddc6504baed5336853015b64` | 600704 | `ee6b90beebc85e2eca2e8422c38cebcdcea9a436317291e3e56eaceeb659dff5` |
| Owned completion Fang `a0f1d3e39a83a2166fac3fb3bda1da8a60331d96` | 610608 | `3c5214738bd7a2ecbffde71742a924a47e8c60ca7e7a675b8e104a97af21feb8` |
| Stock Axum | 1887648 | `c79653931584a3020bbdb174e6554d12d2b0c8deb97a4da2b16a211162818ca6` |
| Shared precision client | 5964635 | `4c9f6e610153aca0b9a7fb866ed712f2285176ace3eb387c911fdbbb7bb8aa93` |

The previous ZIP 17915112704 SHA-256
`0f1c9198a55d5a671bbd2d06b90e458b25fc8e4b0d959f7be5295980a106b97f`
binds those original hashes. A new build differing by even one byte
refuses this study; do not silently substitute. All original server,
Fang API, proof graph, precision client, Axum and Rattle pins are
unchanged. The separate build-shell derivative only disables Python
bytecode writes. The original `measure.py` and `run.py` remain intact.

Each request is the same exact validated stock wire work: alternating
one immediate plaintext and one JSON completion after 20ms, 50:50 by
worker/request parity. Batch16; Fang workers64 and default backlog/queue
unchanged, with the original legacy timerfd and bounded single owned FIFO
coordinator respectively. Axum uses its original release fixture. These
are end-to-end scheduler implementations, **not an equal scheduler**,
a database workload, or a default HTTP/1 regression gate.

All comparisons run on **one** GitHub-hosted Ubuntu24.04 job, four
visible logical CPUs with actual full cgroup v2 ancestor capacity,
disjoint 2+2 complete physical core groups (SMT siblings stay together),
exact affinity probes and unchanged host metadata before/after. A
different processor than the prior run is acceptable for this separate
within-host cohort only. No home or self-hosted runners.

## Predeclared finite ladder and eligibility

512 identical client workers at every offered rate, not 128 at low
rates and more only for a high-rate winner. At 20k offered RPS the
20ms wait class alone implies 200 average waits **if delivered**; that
Little's-law offered value is not a measured number of held requests.
The increased fixed cohort accommodates this hypothesis without
changing server connection/owner limits.

| Offered RPS | Requests per measured sample |
| ---: | ---: |
| 1000 | 16384 |
| 4000 | 24576 |
| 8000 | 48128 |
| 12000 | 72704 |
| 16000 | 96256 |
| 20000 | 120832 |

Requests are at least 16,384 and at least six nominal scheduled seconds,
rounded upward to an even count per client. The shared precision client
is unchanged; only the outer supervisor timeout is fixed at 45s for
every arm, to bound refusals. Its final busy window is at most 200us;
at 20k RPS a full-window envelope is four CPUs before I/O, whereas
the two-CPU <90% headroom guard admits less than 90us **actual total
client CPU/request** at 20k. This is a risk, not an observed ceiling.
Per-system actual client CPU/request, achieved rate, late/blocked,
server/no-headroom and TCP/wire refusal counts are retained for every
rate. A client ceiling means the comparison is not qualified, **not**
a Fang loss or a memory advantage. No pacing retune is permitted here;
a future separately approved method must bridge 1k/4k under its new
settings before comparing any slope. Uninstrumented `run.sample` still does
readiness, warmup and the exact fixed-rate shared measurement.

Before comparison, two mirrored runs of both byte-identical physical
copies of **each of the three systems at every fixed rate** (72
qualification samples). A complete rate is prospectively admitted
only if **all twelve** qualification samples succeed, meet at least
99% of offered rate, have <90% actual two-CPU server/client share,
no >=50% late-sends or worker-busy blocked contribution to either
class's slowest percent, and exact zero deltas for ListenOverflows,
ListenDrops, TCPSynRetrans and RetransSegs. A refused rate stays in the
report with every raw qualification row. It enters no timed ranking and
is never rescued by a later diagnostic result, a lower rate, a retry,
or another concurrency. This is a fixed prospective whole-rate gate,
not posthoc outlier removal.

Every admitted cell follows all six balanced Williams orders on the
six independent physical copies (36 samples/cell, at most 216 timed
rows). The two copies per system preserve within-host A/A dispersion.
If any comparison arm is refused or incomplete, retain all rows but
publish no intervals/ranking for that rate. Compare CPU/request,
delivered RPS, absolute per-class P50/P95/P99/P99.9, extended tail
counts and whole-process peak VmHWM RSS. Paired log-ratio intervals
use six block repetitions, not millions of requests as independent
observations. The fixed offered-rate test measures delivered work,
not maximum RPS or a clean default-path 1% gate.

## Separate process-residency diagnosis

After the timed comparison stage, the six same-image physical copies
have a separate, fixed one-sample diagnostic in each rate (36 attempted,
including the refused rates), with no effect on timed samples or
qualification. A diagnostic may itself miss offered load and retains
that status. It never rescues a refused rate or turns a noisy result
into a benchmark.

For the exact owned child process, verify executable inode/start identity
and bounded procfs input, record status VmRSS/VmHWM/RssAnon/RssFile/
RssShmem/Threads, smaps_rollup and mutually exclusive sanitized VMA
categories (heap, named stack, private anonymous writable, other
anonymous, executable file, other file, special mapping). Retain per-VMA
category/permission/field projection and aggregate, with raw smaps hash;
no raw addresses/pointers or paths. Separate sequential rollup/map reads
can legitimately differ while active; report the difference, do not
force equality. Optional bounded sampled stack-pointer VMA attribution
is nonexclusive and not stack allocation usage. FD categories record
actual sockets/timerfd/eventfd/epoll counts and vanished/read-denied
coverage, not held/queued requests.

Observe idle listener-ready before a request, after exact warmup, two
fixed one-third/two-thirds offsets in the active client subprocess
window, after complete drain, and fixed one-second quiescence. The
active samples require the client alive at start and end and positive
server CPU progress across them; their offsets are relative to process
spawn, **not** exact generator schedule start. The diagnostic itself
can add observer overhead and is explicitly not timing evidence.
Missing/inaccessible maps, invalid process identity, incomplete
diagnostic data, failure/rate/headroom/TCP refusal and forced shutdown
remain visible; no hidden selection. The unchanged server binaries
do not expose actual coordinator queue depth or held ownership; mark
unavailable (offer-only 50% x 20ms value is not a measured quantity).
Neither FD counts nor instruction size explain allocations or a leak.

No automated merge or performance claim. A real crossover requires
eligible observed points on both sides; do not draw a crossing from
separate hosts, ineligible higher rates or extrapolation. Keep CPU,
RPS, P99/P99.9 and correctness together before suggesting a fix.
