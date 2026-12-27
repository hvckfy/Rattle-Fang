> Separate fixed-rate qualification branch: the new source, exact six 20 ms rows,
> controlled-client eligibility and refusal semantics are described in [FIXED-RATE.md](FIXED-RATE.md).
> The original one-second closed-loop stagger design below is preserved as
> historical evidence only. It is not the active workload on this separate ref.

# Active stagger qualification: private research only

This exact owner-push research branch is for #231. It is not a PR, release,
runtime stack-size or allocator change, an active performance or memory
comparison, an Axum comparison, or a recommendation about worker count.
Do not merge this directory or workflow.

## Exact historical input

Runtime checkout: 1d9f740dca1430ea5ce5086a0c7fe2598274ce6e, tree
a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d. All runtime, proofs, build
rules, original benchmark and existing Go client are immutable. The
research-only fixture is exactly the same Git blob
94cd9bbd579801f4de83e940653361c6cddd88df, 5,671 bytes, as both previous
research runs. Exact hosted native293, exchange, physical publication
and verdict, strict complete source/compiler/proof graph, no fallback
and no declared root axiom ledger remain mandatory. Fresh actual one
strict O3 image shared by all geometries must match the original
historical actual image bytes:

| image | bytes | SHA-256 |
| --- | ---: | --- |
| Fang fixture | 600704 | 1fe51b2cf9f7a5d8296e93b58668d6031026d0b9efa1fe99281279c151c09215 |
| Go client | 5964531 | fe05da81d8b3d86dcdde845d5c52e267d77ca13df7391dff199591077e5fa8e3 |

Any mismatch refuses before qualification. The existing pinned Go1.26.12
source, tests and build, native/proof/exchange and observer finite controls
remain exact. No local execution or alternative image is admitted.

The original active run 52009661673 attempted 24 rows and passed four,
with no eligible comparison; actual transport noise was retained and not
attributed to a proposed mechanism. The separate idle run 52014531164
passed all 12 one-request rows and found a descriptive startup memory
difference at fixed total slots. Neither earlier set is combined with
this study. It does not establish active load or per-stack bytes.

## Fixed prospective qualification

| Geometry | Live native workers W | Queue Q | Initialized W+Q slots |
| --- | ---: | ---: | ---: |
| A | 64 | 1024 | 1088 |
| B | 1024 | 64 | 1088 |
| C | 1024 | 1024 | 2048 |

At constant total slots A/B changes both native worker count and queue
configuration. At constant workers B/C changes initialized slots. Two
complete mirrored blocks in fixed order:

- Block 1: wait0 ABC, wait20 CBA.
- Block 2: wait20 ABC, wait0 CBA.

Every geometry-delay cell occurs exactly twice. Wait0/20 is the original
synchronous ordinary JSON profile. Each fresh row has exactly one readiness
request, then 1024 clients with four requests **per client** at batch16
warmup and 64 requests **per client** at batch16 measurement. The warmup
expects 4096 responses/1024 connects per row; the measurement expects
65536 responses/4096 connects per row. Full qualifying schedule contains
12 readiness, 49,152 warmup and 786,432 measured responses, total 835,596.
No row reduction, retry, substitution or posthoc favorable subset.

Use the existing unmodified Go client's exact closed-loop source-defined
worker start spread: readiness stagger0 (one client, one request, batch1),
warmup and measured **-stagger=1s** for all 1024 clients in every arm.
No rate, trace, preconnect, generator rewrite, observer inside timed
client subprocess or alternative stagger. Its goroutines release together
at begin, then ordinal i waits until begin + 1s*i/(clients-1); each
worker lazily dials/batches as before. Elapsed includes the initial spread,
and request latency is not latency before the initial schedule. The last
ordinal's due time requires elapsed at least one second in a qualifying
staggered phase. Actual untraced output cannot establish each observed
start or full simultaneous occupancy, particularly zero-delay early
clients that finish while later clients have not started. Later reconnects
can still cluster. This is not a fixed offered rate, exactly 1024 simultaneous
connections or guaranteed removal of TCP noise. No claim follows about
saturation, maximum throughput, Axum or comparable achieved load.

## Fresh row and strict phase gates

Every row has a fresh uniquely named loopback-only namespace and fresh
owned server process; actual absence before creation, initial/selected
namespace identity, exact nonprivileged runner UID/GID/capabilities and
loopback-only route evidence. Restore the same original four runner
resource limit pairs if required by the sudo wrapper. Require same
fixed actual four-logical whole-core 2+2 placement and exact host
profile. Dynamic cgroup occupancy retained per row; original resource
headroom remains mandatory. Same server binary and canonical actual
listener inode / backlog4096, with actual isolated Send-Q calibration.
Kernel may reuse numeric namespace IDs after verified previous deletion.
No global numeric nonreuse claim.

The four selected TCP counters must start at zero and remain zero through
calibration, startup, one readiness, warmup, measured, quiet observation
and child shutdown. An ordinary phase with matching nonzero counters is
not accepted even if its delta is zero. Keep original actual client wire,
TCP, server clock/tick, CPU feasibility, time bounds, worker/FD/pipe and
page-observer checks. No change to original 15s warmup, 45s measured,
120s row, P2 500ms or quiet6s / late1s limits. The bounded schedule step
has at most 1740 seconds for these 12 rows, not an unbounded retry loop.

Actual observations retain original **active** scope, separate from the
idle P1 quiet observation:

- P0 complete parked population before readiness, same original main,
  controller, W-2 shared private futex wait word, two shared epoll FD
  and exact owned stdin pipe/listener identities; no other sockets.
- P1 original immediate post-readiness active memory/FD/stack-map
  observation before the bulk warmup, not the idle six-second P1.
- P2 actual memory observation starts at most 500 ms after measured
  client exit, prior to quiet; no timed instrumentation inside the
  client subprocess.
- P3 fixed six seconds after measured exit, at most one second lateness;
  same exact parked population, private FD and wait identities and
  process; optional same-anchor page neighborhood with original
  no-address/no-PFN/huge page bounds. Partial/unavailable survey remains
  separate from measured process RSS, not zero residency.

Retain exact phase raw stdout/projection hashes, fixed command profile and
one readiness / full warmup / measurement wire counts, timing, CPU, RSS/PSS,
HWM, FD/cohort and map projections. VmHWM is process lifetime, not a phase
peak. Stack-pointer-containing mappings may coalesce and overlap anonymous
categories; no unique physical per-worker stack or causal allocator
conclusion. Raw diagnostic per-phase latency and elapsed are not a
performance acceptance. Do not compute a cross-arm comparison here.

Child cleanup must be exact owned reaped process, exit0, no force, EOF,
empty tail and stderr. Outer namespace cleanup is only after successful
empty PID roster and actual same namespace identity, then remove and
verify absence. If roster or identity cannot be proven or remains
nonempty, preserve handle and stop later rows; do not kill arbitrary PIDs.
Refused row is never repeated; continue only independent predeclared rows
after safe cleanup. All attempted raw receipts, fixed refusal stage and
partial safe evidence retained.

## Qualification only

The outer independent replay verifies exact run/head/base/source images,
per-row namespace preparation/cleanup, fixed schedule/profile, raw
readiness/warmup/measured arrays and whole host/cohort/resource/TCP and
timing gates. It runs even after a refused row or measurement step.
Only all 12 rows eligible with identical fixed host profile yield
"complete_qualified_schedule". No numerical active configuration
comparisons, A/B differences, group medians or throughput ranking are
produced by this workflow; comparison is explicitly null even when all
rows qualify. Failed or missing rows never qualify as a subset. Prior
idle/failed data remain separate. Only after eligible qualification may
a new independently reviewed full 24-row predeclared active memory
experiment use the same staggered schedule. If qualification fails,
retain all actual errors/counters and diagnose, not blindly rerun or
loosen the gates. #565 fixed-offered-rate high-cohort/Axum work remains
independent.
