# Idle worker and slot residency: prospective research only

This owner-push diagnostic is for #231. It is not a PR, release, stack-size
change, allocator intervention, capacity benchmark or Fang/Axum comparison.
Do not merge this directory or workflow.

## Exact historical source and strict images

The runtime checkout is exactly
`1d9f740dca1430ea5ce5086a0c7fe2598274ce6e`,
tree `a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d`. Runtime, proofs, build
rules, public API, original benchmark and existing Go client are immutable.
The research-only fixture is byte-identical to the previous source:
`94cd9bbd579801f4de83e940653361c6cddd88df` (Git object). It retains
the original 27-byte JSON body, connection request cap 100, backlog 4096,
five-second timeout defaults and existing synchronous wait profile. Only
the `--wait-ms=0` ordinary route profile is exercised here.

One fresh strict no-fallback O3 image is materialized and shared by every
row. The complete configured 293-name native and exact exchange tests,
actual proof graph, physical published/verdict byte identity, zero declared
axioms/no fallback and strict graph finite refusals are mandatory. The
Go 1.26.12 client source/tests and build remain the same. Both materialized
images must also match the original actual hosted run's complete bytes:

| Image | Bytes | SHA-256 |
| --- | ---: | --- |
| Fang fixture | 600704 | 1fe51b2cf9f7a5d8296e93b58668d6031026d0b9efa1fe99281279c151c09215 |
| Go client | 5964531 | fe05da81d8b3d86dcdde845d5c52e267d77ca13df7391dff199591077e5fa8e3 |

Any mismatch refuses before a comparison. No comparable substitute binary,
local execution or unrelated proof result is admitted. The prior active
research driver remains exact source for its existing observer, native,
image, single request and cleanup helpers; this workflow never invokes
its active main.

## Fixed idle schedule

| Geometry | Live native workers W | Queue Q | Initialized W+Q slots |
| --- | ---: | ---: | ---: |
| A | 64 | 1024 | 1088 |
| B | 1024 | 64 | 1088 |
| C | 1024 | 1024 | 2048 |

At constant total slots A/B changes both native worker count and queue
configuration. At constant workers B/C changes slot/configuration capacity.
The same ordinary GET does not use deferred admission. Source layout and
simultaneous work differ. Do not infer an exact pure-worker or pure-slot
byte cost. The main and stdin controller add two native threads.

Every geometry has exactly four observations in four mirrored-order
blocks: ABC, CBA, BCA, ACB. Every pair occurs in each relative order twice.
This is not a fully balanced ordinal-position Latin square. Each row has
a fresh server process and newly created, uniquely named, isolated
loopback-only network namespace. The namespace must be absent before
creation; its actual identity and privilege-free parent/server association
are validated in that row. The original host namespace remains separate.
The actual quota chain, original runner resource limit pairs and all
existing FD/task/memory/stack/address-space capacity refusals are retained;
no stack size or resource allowance changes. Four complete logical CPUs,
fixed whole-core 2+2 placement, exact topology and fixed host profile must
match for all 12 rows. Dynamic cgroup occupancy is retained per row and
does not have to be numerically identical.

Only two phases:

- P0: the actual complete parked worker population before any HTTP request.
  The original exact main/controller/futex/epoll counts, shared private
  futex wait word, same epoll FD, exact owned stdin pipe and listener FD,
  zero other sockets, same identities in the bracket, actual effective
  backlog 4096 and original bounded startup observer are required.
- The existing one-client, one-request, batch-one Go JSON readiness
  request validates actual status, content type, full body and close.
  No warmup, bulk request, active measurement, stagger, rate or trace
  mode is called. Request count, wire, CPU/outer wall and TCP gates
  are unchanged. Its isolated raw elapsed time is not a benchmark.
- P1: a **new quiet post-one-request observation** at the original six
  seconds after readiness client exit, with at most one second lateness.
  This is the original P3 parked observer applied to a different workload,
  not the earlier active P1 or an active P3. It requires the complete
  same population, controller, wait/FD/pipe identities, exact live
  listener and same process/binary; the two epoll watchers may swap roles
  only under the previously admitted exact private identity rules.
  No acceptance retry follows a missed phase window.

Actual isolated Send-Q calibration uses only listener probes, not HTTP
requests. The four selected TCP counters must start at zero in the fresh
namespace and remain zero through calibration, startup, readiness, quiet
observation and child cleanup. Actual same-owner child shutdown, empty
stdout tail, EOF, empty stderr and no force are mandatory. The outer
wrapper removes only the same verified namespace after a successful
empty PID roster read; it preserves the handle and stops subsequent rows
on read/identity failure or any remaining member. No arbitrary process is
killed. A refused row is not repeated; later independent rows may proceed
only after successful verified cleanup. Fresh namespace handles may have
kernel-reused numeric identities after an earlier deletion; no claim of
global nonreuse is made.

## Observations and refusal policy

P0 and P1 process VmRSS/HWM, smaps_rollup RSS/PSS/anonymous/private,
canonical map classes and overlapping stack-pointer-containing VMA
aggregates are collected using the same fixed bounds. These VMAs can
coalesce across native threads; they are not per-thread allocated stacks
or unique physical bytes. Optional page flags use the original fixed
offsets and full huge-page/no-low-bit rules. A partial/unavailable optional
page survey is retained as such and does not invalidate otherwise
admissible whole-process RSS. No PFN, pointer, raw syscall, TID list,
arbitrary process text, address or credential appears in the artifact.
Coarse task ticks are observations, not proof of actual worker execution.

The independent outer replay runs even after a refused measurement step
and binds each retained row, readiness raw stdout, admission, actual
namespace cleanup and exact graph/image proof receipts to its run/head and
planned row. Missing or structurally failed rows are retained as such;
no partial favorable subset is compared. Only all 12 passed rows and
matching fixed host profiles permit descriptive paired A/B (fixed total
slots), B/C (fixed workers), within-process P1-P0 and mirrored repeat
contrasts. No confidence interval, speedup, throughput, maximum load,
performance regression decision, precise per-stack attribution or
production/Axum ranking follows from this idle-only diagnostic.

The previous hosted active run 52009661673 is separately retained, with
no complete eligible comparison (24 rows attempted, four passed, TCP
noise). Its earlier diagnostic raw observations are not pooled with these
new prospective rows. A subsequent active staggered scheduling
qualification would be a separate predeclared experiment, not part of
this source or its acceptance condition.
