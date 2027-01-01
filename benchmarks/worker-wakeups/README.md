# Worker wake-ups

This diagnostic for [#800](https://github.com/hvckfy/Rattle-Fang/issues/800) and
its source [#757](https://github.com/hvckfy/Rattle-Fang/issues/757) looks at slow
requests of 64 clients while server and client run on different cores. It asks
three questions about P99 of the server time on open connections:

1. **Is it higher with Fang than with Axum?** No, at none of the tested loads.
   In the two cells that pass all limits, it is 42% and 30% lower.
2. **Do wake-ups by the `send` of the client explain the slow requests?** No.
3. **Does the placement of the woken threads explain them?** In part, with Fang
   at 80% load.

It changes no server code. The
[report](https://github.com/hvckfy/Rattle-Fang/issues/800#issuecomment-8266154925)
has more tables.

## Setup

- **Servers:** Fang at `106a7ee4a6f0c652ea5de6cedb7e72a0b1816851`, a
  byte-identical copy of it and Axum 0.8.9. The release v0.2.1 builds the
  [same Fang binary](https://github.com/yusuff84/Rattle-Fang/actions/runs/53044366677).
- **CPUs:** the server has the two threads of one core and the client those of
  the other core, as in
  [`matrix=apart`](../../docs/benchmarks.md#server-and-client-on-different-cores).
- **Load:** 64 clients request `/plaintext` with at most 64 requests per
  connection, at 50%, 65% and 80% of the lower of the two capacities on that
  runner. The median rates are 107,755, 140,079 and 172,400 requests per second.
  A sample has 131,072 requests.
- **Client:** the [common client](../client/main.c). It `sleeps` in
  `epoll_pwait2`, or `polls` with `-spin`.
- **Trace:** an eBPF program takes the times of the client's `send`, the arrival
  in the socket of the server, the wake-up that it causes, the start of the
  thread, the read and the write of the server, and the arrival and the read at
  the client. It matches them to the client's own times by connection.
- **Repetitions:** eight in balanced order on each of 24 hosted runners, with and
  without the tracer.

**Three latencies.** The server time runs from the send of a request until the
kernel receives the response. The scheduled time starts when the request was
due, so it includes the delay that a slow response adds to the next request of
its client. The end-to-end time, `Whole` in `matrix=apart`, also includes late
sends and the wait until the client reads the response.

## Decision rules

The [rules](https://github.com/hvckfy/Rattle-Fang/issues/800#issuecomment-8264617272)
and the [limits](https://github.com/hvckfy/Rattle-Fang/issues/800#issuecomment-8264669982)
were fixed before the first sample.

- **A gap** needs a 95% interval above zero for the change of P99 of the server
  time from Axum to Fang, without the tracer.
- **The two copies of Fang** differ by at most 5% as the mean over all cells.
- **A cell is open,** not equal, if the interval of the two copies is wider than
  ±10 points, if more than 5% of its samples miss the rate or send late, or if
  P99 of the late sends differs between Fang and Axum by more than 10% and half
  of the time between two sends.
- **Wake-ups explain** the slow requests only if they are more frequent among
  the slowest 1% than among all, and if the delay of the woken threads makes up
  at least half of the difference between the servers there.
- **The placement explains** them only if P99 of Fang falls without the limit
  that is described below, and by more than that of Axum.

A change is the median of the paired ratios of a runner. Tables show the mean
over the runners with a 95% interval of Student's t.

## Result

All 12,240 samples completed. P99 of the **server time** on open connections:

| Load, client | Fang, µs | Axum, µs | Change | Runs 1 and 2 | Copy against Fang |
| --- | ---: | ---: | ---: | ---: | ---: |
| 50%, sleeps | 53 | 93 | −42% (−49 to −34) | −43% / −40% | +1% (−2 to +4) |
| 65%, sleeps | 104 | 207 | −38% (−47 to −28) | −40% / −37% | −2% (−13 to +11) |
| 80%, sleeps | 245 | 317 | −24% (−33 to −14) | −29% / −19% | −2% (−12 to +9) |
| 50%, polls | 55 | 88 | −30% (−42 to −17) | −34% / −26% | +1% (−3 to +4) |
| 65%, polls | 77 | 252 | −55% (−62 to −46) | −55% / −55% | +2% (−8 to +13) |
| 80%, polls | 212 | 304 | −33% (−43 to −21) | −26% / −39% | −9% (−22 to +7) |

- **Passed:** both cells at 50%.
- **Open:** all others. The interval of the two copies has a half-width of 10.5
  to 14.6 points there. At 80% with the sleeping client the late sends differ too.
- **The two copies** differ by −1.6% as the mean over all cells.
- Runs 1 and 2 have 12 runners each and agree on the direction in every cell.

P99 of the **scheduled** time:

| Load, client | Fang, µs | Axum, µs | Change | Copy against Fang |
| --- | ---: | ---: | ---: | ---: |
| 50%, sleeps | 74 | 104 | −35% (−43 to −27) | +0% (−2 to +3) |
| 65%, sleeps | 118 | 221 | −36% (−47 to −23) | −1% (−12 to +13) |
| 80%, sleeps | 336 | 390 | −15% (−33 to +7) | −3% (−19 to +16) |
| 50%, polls | 71 | 104 | −28% (−39 to −17) | −0% (−4 to +4) |
| 65%, polls | 103 | 304 | −57% (−65 to −46) | +1% (−9 to +13) |
| 80%, polls | 310 | 556 | −39% (−57 to −14) | −12% (−32 to +14) |

P99 of the **end-to-end** time:

| Load, client | Fang, µs | Axum, µs | Change | Copy against Fang |
| --- | ---: | ---: | ---: | ---: |
| 50%, sleeps | 109 | 274 | −50% (−57 to −41) | +1% (−7 to +9) |
| 65%, sleeps | 314 | 832 | −50% (−62 to −34) | +1% (−17 to +22) |
| 80%, sleeps | 1,270 | 2,286 | −25% (−45 to +0) | −6% (−25 to +19) |
| 50%, polls | 85 | 132 | −28% (−39 to −15) | +1% (−5 to +7) |
| 65%, polls | 156 | 482 | −50% (−60 to −36) | +8% (−12 to +33) |
| 80%, polls | 978 | 1,833 | −39% (−54 to −20) | −3% (−27 to +29) |

CPU time, thread switches and late sends, Fang / Axum:

| Load, client | Server CPU, µs/request | Change | Client CPU, µs/request | Change | Server switches/request | Late sends P99, µs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 50%, sleeps | 12.4 / 13.1 | −6% (−7 to −5) | 14.4 / 13.7 | +4.6% (+4.0 to +5.2) | 0.97 / 0.38 | 29 / 32 |
| 65%, sleeps | 10.1 / 11.7 | −15% (−15 to −14) | 12.3 / 11.8 | +2.4% (+1.9 to +2.9) | 0.64 / 0.24 | 33 / 33 |
| 80%, sleeps | 9.0 / 10.7 | −15% (−16 to −13) | 10.7 / 10.5 | +1.2% (+0.7 to +1.7) | 0.36 / 0.11 | 39 / 30 |
| 50%, polls | 10.7 / 11.0 | +1% (−3 to +6) | 18.9 / 18.9 | −0.0% (−0.1 to −0.0) | 1.00 / 0.32 | 14 / 11 |
| 65%, polls | 9.7 / 11.0 | −12% (−14 to −11) | 14.6 / 14.6 | −0.1% (−0.1 to +0.0) | 0.72 / 0.23 | 16 / 14 |
| 80%, polls | 8.8 / 10.4 | −14% (−16 to −12) | 11.9 / 11.9 | −0.0% (−0.1 to +0.0) | 0.44 / 0.13 | 20 / 18 |

Other percentiles, Fang / Axum and the change. All of them include the first
request of a connection, except the first column:

| Load, client | Server time P50, open connections, µs | Server time P99.9, µs | End-to-end P50, µs | P95, µs | P99.9, µs |
| --- | ---: | ---: | ---: | ---: | ---: |
| 50%, sleeps | 19 / 24, −21% | 150 / 484, −59% | 38 / 44, −14% | 66 / 75, −13% | 1,014 / 2,613, −55% |
| 65%, sleeps | 19 / 25, −22% | 334 / 543, −29% | 40 / 45, −10% | 76 / 90, −12% | 1,882 / 3,208, −40% |
| 80%, sleeps | 25 / 37, −27% | 681 / 519, +30% | 47 / 57, −13% | 150 / 195, −13% | 3,175 / 4,294, −2% |
| 50%, polls | 13 / 16, −13% | 272 / 547, −43% | 18 / 21, −13% | 45 / 50, −13% | 842 / 957, −32% |
| 65%, polls | 14 / 20, −22% | 306 / 544, −40% | 23 / 27, −14% | 52 / 65, −16% | 872 / 1,805, −43% |
| 80%, polls | 18 / 28, −26% | 565 / 488, +10% | 27 / 36, −17% | 87 / 143, −20% | 2,942 / 3,415, −18% |

**P99.9 of the server time is higher with Fang at 80% with the sleeping client:**
+30% (+10 to +53), on 18 of 24 runners. With the polling client the change is
+10% (−9 to +32). One in 64 requests is the first of its connection, and
[these are slower there](#new-connections-an-observation).

### Wake-ups by the send

The share of requests whose `send` wakes a server thread, with the tracer:

| Load, client | Fang: all | Fang: slowest 1% | Difference, points | Axum: all | Axum: slowest 1% | Wake delay in the slowest 1%, Fang − Axum, µs | Server time there, Fang − Axum, µs |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 50%, sleeps | 45.1% | 38.8% | −11.2 (−16.7 to −5.8) | 16.2% | 0.4% | +2.7 (+1.9 to +3.5) | −169 (−235 to −103) |
| 65%, sleeps | 22.9% | 8.5% | −10.1 (−13.6 to −6.6) | 6.2% | 0.0% | +1.6 (+1.3 to +1.9) | −96 (−146 to −47) |
| 80%, sleeps | 12.4% | 4.6% | −7.0 (−8.3 to −5.7) | 0.4% | 0.0% | +1.4 (+1.2 to +1.7) | −142 (−204 to −79) |
| 50%, polls | 60.5% | 20.7% | −35.4 (−40.3 to −30.5) | 16.3% | 0.4% | +1.0 (+0.7 to +1.3) | −202 (−257 to −148) |
| 65%, polls | 32.6% | 8.2% | −20.1 (−24.5 to −15.7) | 7.0% | 0.1% | +1.2 (+0.9 to +1.5) | −156 (−202 to −110) |
| 80%, polls | 17.0% | 4.6% | −11.3 (−13.8 to −8.8) | 1.3% | 0.0% | +1.2 (+0.9 to +1.4) | −150 (−210 to −89) |

Such requests are rarer among the slowest 1%, with both servers. The wake-ups
still cost the client CPU time: the median `send` with one takes 7 to 9 µs and
any other about 4 µs.

### Placement of the threads

Linux looks for a free CPU for a woken thread only while the CPUs that share a
cache are not too busy (`SIS_UTIL`). With four such CPUs the limit is about 74%,
and the client counts too. The table shows the change when this limit is off:

| Load, client | Fang P99 | Axum P99 | Fang P99 against Axum P99 | Fang P50 | Fang server CPU |
| --- | ---: | ---: | ---: | ---: | ---: |
| 50%, sleeps | −3% (−6 to −0) | −6% (−20 to +11) | +3% (−13 to +21) | +0% (−0 to +0) | +2% (+1 to +3) |
| 65%, sleeps | −12% (−22 to −1) | +4% (−9 to +20) | −16% (−31 to +2) | −7% (−10 to −4) | +10% (+9 to +12) |
| 80%, sleeps | −24% (−32 to −14) | +0% (−9 to +10) | −24% (−32 to −14) | −23% (−27 to −19) | +10% (+8 to +11) |
| 50%, polls | −23% (−28 to −17) | −9% (−22 to +7) | −15% (−28 to +0) | +1% (−1 to +2) | +8% (+6 to +10) |
| 65%, polls | −15% (−27 to −2) | +3% (−8 to +15) | −18% (−32 to −0) | −4% (−6 to −2) | +9% (+9 to +10) |
| 80%, polls | +2% (−18 to +25) | −1% (−8 to +8) | +2% (−18 to +28) | −13% (−16 to −10) | +7% (+6 to +8) |

The rule holds at 80% with the sleeping client, in both runs. With the polling
client it holds at 65% only for both runs together, and at 50% only in run 2. The
search costs Fang 7% to 10% more CPU time per request at 65% and 80%.

Share of the time in which one server CPU is free while a ready server thread
waits at least 50 µs for its start, with the limit and with a free search:

| Load, client | Fang | Fang, free search | Axum | Axum, free search |
| --- | ---: | ---: | ---: | ---: |
| 50%, sleeps | 7% | 5% | 1% | 1% |
| 65%, sleeps | 32% | 9% | 2% | 2% |
| 80%, sleeps | 21% | 9% | 1% | 1% |
| 50%, polls | 10% | 5% | 1% | 1% |
| 65%, polls | 26% | 11% | 2% | 2% |
| 80%, polls | 21% | 12% | 1% | 1% |

**This is a diagnostic.** The setting is global, needs root and stays off only
on these runners. Do not change it on a server because of this table.

### New connections, an observation

**This needs its own confirmation.** It was not in the rules, and only the
second run has these times. A sample has about 2,000 first requests:

| Load, client | First request P99, Fang / Axum, µs | Change | Runners with a higher P99 of Fang | Last request P99, Fang / Axum, µs | Change |
| --- | ---: | ---: | ---: | ---: | ---: |
| 50%, sleeps | 112 / 139 | −21% (−34 to −5) | 3 of 12 | 43 / 78 | −43% (−56 to −26) |
| 65%, sleeps | 358 / 241 | +52% (+7 to +116) | 10 of 12 | 104 / 192 | −34% (−48 to −17) |
| 80%, sleeps | 1,227 / 392 | +190% (+85 to +354) | 10 of 12 | 263 / 302 | −14% (−30 to +7) |
| 50%, polls | 160 / 150 | +15% (−12 to +51) | 9 of 12 | 33 / 60 | −37% (−52 to −17) |
| 65%, polls | 318 / 318 | +5% (−14 to +30) | 5 of 12 | 66 / 204 | −60% (−69 to −47) |
| 80%, polls | 872 / 483 | +83% (+23 to +173) | 9 of 12 | 187 / 305 | −36% (−51 to −17) |

With a free search, P99 of these first requests falls by 46% (−57 to −32) at 65%
and by 58% (−66 to −48) at 80% with the sleeping client. At 80% it then no
longer clearly differs from Axum: +17% (−18 to +67).

### Slow requests

Requests on open connections above a limit, per million, from all times of the
second run. P99.9 and P99.99 are medians over its 12 runners:

| Load, client | Server | Requests | over 200 µs | over 500 µs | over 1 ms | over 5 ms | P99.9, µs | P99.99, µs |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 50%, sleeps | Fang | 12.4 million | 1,458 | 275 | 19 | 0 | 243 | 621 |
| 50%, sleeps | Fang, copy | 12.4 million | 1,268 | 302 | 44 | 0 | 192 | 554 |
| 50%, sleeps | Axum | 12.4 million | 10,560 | 3,972 | 406 | 0 | 563 | 1,385 |
| 65%, sleeps | Fang | 12.4 million | 7,267 | 2,003 | 38 | 0 | 453 | 634 |
| 65%, sleeps | Fang, copy | 12.4 million | 6,250 | 1,404 | 80 | 0 | 414 | 597 |
| 65%, sleeps | Axum | 12.4 million | 14,415 | 4,185 | 333 | 0 | 606 | 795 |
| 80%, sleeps | Fang | 12.4 million | 16,085 | 2,829 | 147 | 0 | 483 | 1,024 |
| 80%, sleeps | Fang, copy | 12.4 million | 16,208 | 2,657 | 122 | 0 | 542 | 1,021 |
| 80%, sleeps | Axum | 12.4 million | 38,881 | 5,888 | 301 | 0 | 589 | 879 |
| 50%, polls | Fang | 12.4 million | 2,734 | 821 | 112 | 0 | 282 | 854 |
| 50%, polls | Fang, copy | 12.4 million | 3,291 | 1,028 | 127 | 0 | 391 | 941 |
| 50%, polls | Axum | 12.4 million | 7,707 | 3,015 | 455 | 0 | 544 | 1,577 |
| 65%, polls | Fang | 12.4 million | 4,658 | 706 | 42 | 0 | 383 | 548 |
| 65%, polls | Fang, copy | 12.4 million | 5,856 | 1,458 | 51 | 0 | 425 | 736 |
| 65%, polls | Axum | 12.4 million | 17,882 | 6,947 | 738 | 0 | 558 | 986 |
| 80%, polls | Fang | 12.4 million | 11,959 | 1,409 | 72 | 0 | 474 | 899 |
| 80%, polls | Fang, copy | 12.4 million | 13,394 | 2,345 | 148 | 0 | 492 | 968 |
| 80%, polls | Axum | 12.4 million | 40,871 | 9,159 | 398 | 0 | 566 | 906 |

## Is the trace valid?

- **Matching:** 163 of 830 million requests have no match, and the tracer lost
  none of 1.7 billion events.
- **Known delays:** the [control server](../slow_server.rt) adds 10 or 200 µs
  between its read and its write. The trace shows +9.95 to +10.17 µs and +200.2
  to +200.5 µs.
- **Arrival** means that the kernel puts the bytes into the socket, over
  loopback. It is neither the return of `epoll_wait` nor an arrival from a
  network.
- **Cost:** the tracer raises P99 of the server time by up to 49% (+34 to +67).
  Only the table of the wake-ups and the shares of free CPUs use traced samples.

## Runs and data

| Run | Runners | Samples | Failed |
| --- | ---: | ---: | ---: |
| 1: [53033173735](https://github.com/yusuff84/Rattle-Fang/actions/runs/53033173735) | 1 to 12 | 6,120 | 0 |
| 2: [53034147537](https://github.com/yusuff84/Rattle-Fang/actions/runs/53034147537) | 13 to 24 | 6,120 | 0 |

[Run 53032890299](https://github.com/yusuff84/Rattle-Fang/actions/runs/53032890299)
stopped before its first sample and does not count.
[Run 53042324632](https://github.com/yusuff84/Rattle-Fang/actions/runs/53042324632)
recomputed the percentiles of run 2 from the time of every request, and all of
them matched. The commit of each run has the workflow, the scripts and the
tracer.

- [samples.csv](samples.csv) has the 5,760 samples without the tracer. `search`
  is `limited` with the default limit and `free` without it. `first_p99_us` and
  `last_p99_us` exist for run 2 only. `valid` is 0 for the 15 samples that missed
  the rate or sent late. Every table without traced samples follows from this
  file, except those of the slow requests and of the runners.
- [traces.csv](traces.csv) has the medians of the traced samples of each runner,
  without the control servers.

The logs and the times of single requests expire on 2027-03-31.

| Runner | CPU | Linux | Server / client CPUs | Capacity, Fang / Axum, req/s | Peak memory, MiB |
| ---: | --- | --- | --- | ---: | ---: |
| 1 | AMD EPYC 9V45 | 7.0.0-1020-azure | 2,3 / 0,1 | 193,631 / 182,243 | 3.9 / 5.0 |
| 2 | Intel Xeon 6973P-C | 7.0.0-1020-azure | 2,3 / 0,1 | 321,306 / 286,457 | 3.9 / 4.9 |
| 3 | Intel Xeon Platinum 8573C | 7.0.0-1020-azure | 2,3 / 0,1 | 246,882 / 212,231 | 3.9 / 4.9 |
| 4 | Intel Xeon 6975P-C | 7.0.0-1018-aws | 1,3 / 0,2 | 333,783 / 298,064 | 3.9 / 5.0 |
| 5 | AMD EPYC 7763 | 7.0.0-1020-azure | 2,3 / 0,1 | 146,391 / 128,149 | 3.9 / 4.9 |
| 6 | Intel Xeon Platinum 8573C | 7.0.0-1020-azure | 2,3 / 0,1 | 252,289 / 216,466 | 3.9 / 5.0 |
| 7 | Intel Xeon Platinum 8573C | 7.0.0-1020-azure | 2,3 / 0,1 | 242,943 / 210,697 | 3.9 / 5.0 |
| 8 | AMD EPYC 9V45 | 7.0.0-1020-azure | 2,3 / 0,1 | 262,253 / 235,670 | 3.9 / 5.0 |
| 9 | AMD EPYC 9V45 | 7.0.0-1020-azure | 2,3 / 0,1 | 239,773 / 221,669 | 3.9 / 5.0 |
| 10 | Intel Xeon 6975P-C | 7.0.0-1018-aws | 1,3 / 0,2 | 327,485 / 294,764 | 3.9 / 5.0 |
| 11 | AMD EPYC 9V74 | 7.0.0-1020-azure | 2,3 / 0,1 | 160,627 / 149,150 | 3.9 / 5.1 |
| 12 | AMD EPYC 7763 | 7.0.0-1020-azure | 2,3 / 0,1 | 146,115 / 128,049 | 3.9 / 4.9 |
| 13 | AMD EPYC 9V74 | 7.0.0-1020-azure | 2,3 / 0,1 | 198,387 / 175,696 | 3.9 / 5.1 |
| 14 | Intel Xeon 6975P-C | 7.0.0-1018-aws | 1,3 / 0,2 | 323,261 / 294,218 | 3.9 / 5.0 |
| 15 | AMD EPYC 9V45 | 7.0.0-1020-azure | 2,3 / 0,1 | 230,300 / 214,570 | 3.9 / 5.0 |
| 16 | Intel Xeon 6975P-C | 7.0.0-1018-aws | 1,3 / 0,2 | 341,422 / 302,589 | 3.9 / 5.0 |
| 17 | Intel Xeon 6975P-C | 7.0.0-1018-aws | 1,3 / 0,2 | 332,376 / 288,968 | 3.9 / 5.0 |
| 18 | AMD EPYC 7763 | 7.0.0-1020-azure | 2,3 / 0,1 | 150,380 / 131,911 | 3.9 / 4.9 |
| 19 | Intel Xeon Platinum 8573C | 7.0.0-1020-azure | 2,3 / 0,1 | 242,076 / 213,009 | 3.9 / 5.0 |
| 20 | AMD EPYC 9V45 | 7.0.0-1020-azure | 2,3 / 0,1 | 250,113 / 232,309 | 3.9 / 5.0 |
| 21 | Intel Xeon 6975P-C | 7.0.0-1018-aws | 1,3 / 0,2 | 339,011 / 300,353 | 3.9 / 5.0 |
| 22 | AMD EPYC 7763 | 7.0.0-1020-azure | 2,3 / 0,1 | 147,096 / 128,487 | 3.9 / 4.9 |
| 23 | Intel Xeon Platinum 8370C | 7.0.0-1020-azure | 2,3 / 0,1 | 227,859 / 186,601 | 3.9 / 5.0 |
| 24 | Intel Xeon 6973P-C | 7.0.0-1020-azure | 2,3 / 0,1 | 305,206 / 264,241 | 3.9 / 5.0 |

SHA-256 of the binaries:

| Binary | SHA-256 |
| --- | --- |
| Fang and its copy | `a283e6255a58d01b34db8105f84c6be3a6e6cb69dac72aaa017de4e871e223e7` |
| Axum | `c79653931584a3020bbdb174e6554d12d2b0c8deb97a4da2b16a211162818ca6` |
| Client | `1db9a24224e0270934f57b9149d704ab6321da0293bb896e6237474fe3e7d49e` |
| Tracer | `c49a049c36c0f5125fb978c7f33d483d40f104eb25ca0ab9356bd6bc391252fc` |
| Control server | `a44444346421cd05ebc918bbe92190d3b413c8617a7652b84f9203b962a6bce1` |

**Limits:** hosted virtual machines with two cores, loopback, one short response
and 64 clients. Other loads, clients and networks can differ.
