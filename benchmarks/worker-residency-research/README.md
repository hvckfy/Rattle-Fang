# Live-worker residency: prospective research only

This private owner-push experiment is for #231. It is not a PR, release,
runtime stack-size change, allocator intervention, capacity benchmark or
Fang/Axum comparison. Do not merge this directory or workflow.

## Exact factor and workload

The runtime checkout is exactly `1d9f740dca1430ea5ce5086a0c7fe2598274ce6e`,
tree `a5d1b89ca3440a4740a3581afc2e43d5f0dfd74d`. All runtime
source, proof sources, build rules, public API and the existing Go client
are unchanged. The research-only copy of `benchmarks/fang_server.rt`
adds the fixed queue argument. It otherwise retains the old routing,
static 27-byte JSON body, connection request cap 100, backlog 4096,
five-second timeout defaults and existing synchronous 20ms sleep.
No deferred/adaptive/mixed/SSE profile is admitted for the new queue
argument. The three geometries use one freshly materialized, exact
no-fallback, axiom-free O3 image; the original benchmark source remains
untouched. The same pinned Go 1.26.12 client source and binary are used
for every row, with ordinary closed-loop keep-alive and no rate, trace,
stagger, retries or pipelining.

| Geometry | Live native workers W | Queue Q | Initialized W+Q slots |
| --- | ---: | ---: | ---: |
| A | 64 | 1024 | 1088 |
| B | 1024 | 64 | 1088 |
| C | 1024 | 1024 | 2048 |

At constant total slots A/B changes both native worker count and queue
configuration. At constant workers B/C changes slot/configuration
capacity. The same ordinary GET does not use deferred admission. Source
layout and simultaneous work differ; do not infer an exact pure-worker
or pure-slot byte cost. The main and stdin controller add two native
threads. The controller's one-byte caller read actually uses the fixed
8192-byte Rattle `BufReader` read on FD0.

Every row uses a fresh server process, 1024 clients, 64 requests **per
client**, batch16, one separate validated readiness request and four
warmup requests per client. Delays 0 and 20ms are separate fixed
conditions. The synthetic synchronous wait is not a database workload.
The four predeclared blocks, with two mirrored orders per delay, are:

1. 0ms A/B/C, 20ms C/B/A.
2. 20ms A/B/C, 0ms C/B/A.
3. 0ms B/C/A, 20ms A/C/B.
4. 20ms B/C/A, 0ms A/C/B.

24 rows, 65,536 measured requests per row, 1,572,864 measured and
1,671,192 wire requests including warmup/probes. Every expected response
is validated by the pinned client. No selective retries. A refused,
missing or malformed row makes the whole comparison unavailable,
including a mismatch of the quiet cohort, wire, clock, TCP, process
identity or cleanup. A bounded startup readiness poll is not a
measurement retry. Further independent scheduled rows may still be
collected after a safely reaped refusal. All attempted raw receipts
remain visible; no favorable subset. Pagemap refusal alone is separately
labeled and does not invalidate valid whole-process RSS.

## Actual hosted admission and scope

One GitHub-hosted Ubuntu24.04 x86-64 job; physical-core-contained
2+2 affinity, actual four-logical CPU capacity including the true-root
cgroup quota semantics, observed pids/memory/fd/address-space/stack
limits. The transient sudo namespace wrapper restores only the exact
original four unprivileged runner limit pairs, which the observer checks
after UID/GID drop; there is no increase above those or different stack
size. No substitutions of worker or client
counts if the host cannot sustain them. Isolated fresh loopback-only
network namespace, no nonlocal routes, actual positive effective backlog
4096 and owned listening socket with no receive backlog. The observer
and server are the expected unprivileged UID/GID with zero permitted,
effective and ambient capabilities. The exact client inherits the
observer's namespace and dropped credentials with fixed affinity; no
client instrumentation during the timed window. The namespace handle is removed only after its actual original
namespace identity before and after a successful empty process-roster read. A failed
identity/read or a nonempty roster preserves the handle and refuses the
whole run; there is no arbitrary-PID kill. A reaped server's stdout must
reach EOF under a one-second nonblocking 128-byte drain (the bounded
129th-byte overflow is refusal), otherwise stop further rows. Outer
source/evidence replay requires observed successful cleanup. No production host, self-hosted runner, sudo
inside the observer, network connection outside the namespace or
credential access.

Native gate: exact current base 293 configured/executed test names,
actual no-fallback and zero-axiom proof graph, physical native
verdict/publication/wrapper/runfiles/test.log and fresh independent
exchange. Strict O3 gate: exact full Fang and pinned Rattle/compiler
source, 42 logical roots/1759 source leaves, actual selected graph and
68 graph corruptions, actual independently retained verdict, published
and installed ELF bytes. Both gates precede any research requests.
Fresh unchanged Go client tests/build, exact original source, raw
physical binary copy and digest. Source and artifact rebind on measure
and replay. No general theorem about OS behavior, allocator behavior or
memory residency is claimed.

## Phases and retained evidence

P0 is before *any* HTTP request: exact W+2 same-PID native cohort,
main PID, one controller blocking in same owned stdin FIFO, W-2
futex-waiting workers on the same aligned private untimed wait word,
and two indefinitely blocked epoll waiters on the same actual owned
eventpoll descriptor. The two snapshots must agree on every identity
and role within this phase, and the only socket owned by the server
must be the exact listener. READY alone is not evidence that workers
exist. P1 is after one validated JSON request. P2 starts within 500ms
of measured client subprocess completion, after CPU/TCP endpoints,
before raw JSON parsing. P3 starts at that completion plus six
seconds, within one second, no subsequent traffic. P3 requires the
same exact TID/start population, main/controller, private wait word,
eventpoll identity, and restored private FD roster as P0. Readiness
watcher identities may legitimately swap over the workload; stable
roles are needed within both brackets, not the same two by ordinal.
P1/P2 may have active or otherwise unmatched stack pointers or FDs
which vanish during the active snapshot; coverage and the vanished FD
count are retained rather than assumed. All phase observations are
bounded to 5s, optional page reads to a further internal 1s cutoff
within that observation, row wall at most 120s and entire collection
at most 3480s. Actual predeclared timing or cohort mismatch refuses
the comparison but retains whatever safe process observations occurred.
There is no sampling inside the timed client subprocess. Child process
CPU and bracketed actual group CPUCLOCK_SCHED with independent proc
jiffies are retained, but this is a closed-loop memory diagnostic:
different achieved throughput or CPU saturation cannot be ranked as
equal offered load. No one-percent performance gate is asserted.

Each phase separately retains process VmSize/VmRSS/VmHWM and rollup
RSS, PSS and categories. Private smaps headers are converted to
exclusive mapping categories plus a separate deduplicated
stack-pointer-containing VMA view that **overlaps** those categories.
A VMA may contain stack, TLS or heap and may combine many live threads;
never equate its memory with stack bytes. The process data excludes
kernel socket memory, kernel stacks, page tables and all other
processes. Exact original zero-error, numeric-schema-safe client stdout is retained
with its raw latency arrays and digest; public eligibility independently
requires full connection/response validation. On failure, only bounded schema-safe numeric
projection and error count or size/hash is exported, not raw strings.
P0-P3 raw safe memory observations can survive a row refusal, but no
comparison is computed unless all 24 rows pass. Outer replay checks
the exact retained map/FD and stack-containing VMA projection rosters,
matched/missing coverage and subset metrics, task activity bounds,
chronological phase windows and P0/P3 optional coverage consistency.
These are safe aggregate receipt checks, not per-task private replay. The original TCP
counter roster (ListenOverflows, ListenDrops, TCPSynRetrans, RetransSegs)
must be monotonic and have zero deltas over each wire phase and the
whole isolated row. No claim that every possible TCP loss metric is
measured.

## Optional read-only page neighborhood

Linux 4KiB pages only, no CAP_SYS_ADMIN, no PFN export/retention, no
ptrace, stop, process-memory content read, clear_refs, kpageflags,
madvise or privileged fallback. Observe fixed relative offsets -16..0
around each worker's actual P0 resting syscall SP page, a 17-page
window. The full range must be in the same private writable anonymous
mapping, zero huge/hugetlb metrics, 4KiB kernel/MMU pages, no huge
advice/hugetlb flag and THP eligibility exactly zero. Reject overlaps
with other known worker, main or controller windows, and with an
unavailable main/controller SP there is no complete observation.
At P3 compare the same private virtual addresses, not recentered
windows, exact prior VMA identity and actual same SP page. Two equal
pagemap flag reads in each phase, bracketed by actual task/map
observations, bounded 17x1024x8 bytes per pass; no atomic snapshot claim.
At most 557,056 bytes total flag records for two passes across P0/P3.
Low bits are discarded immediately. Export only aggregate
present/absent/swapped transitions and present-only exclusive or
file/shared-anon flag hints by relative page offset, with exact
coverage. If page flags are inaccessible, unstable or only partly
matched, this is separately unavailable or descriptive partial, no
population extrapolation and no substitution for RSS. A page may be
shared/zero/aliased; do not claim unique physical RSS, subtract from
process RSS, or identify exact stack bytes. No static stack bound or
allocator attribution from this run.

The full comparison, if eligible, reports absolute KiB/byte metrics,
four raw rows per geometry/delay, paired A/B fixed-slot and B/C
fixed-worker changes within each block and mirrored same-geometry
repeat differences. The P0-to-P3 current RSS change is separate from
process HWM. Four repeated configurations provide descriptive
variation, not statistical confidence or a universal scaling law.
No Axum, no maximum-throughput or neutral-performance claim. Historical
#227/#234/#242 results remain distinct; no comparison to a new host
or revision as though matched.
