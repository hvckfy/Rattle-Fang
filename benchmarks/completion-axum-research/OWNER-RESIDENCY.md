# #565 passive queue/residency diagnosis (research only)

The original fixed 512-client study remains immutable at
`0b7e15ad2c64351f994526e9a3051b9cf7bf9e91`, run
[51967054993](https://github.com/hvckfy/Rattle-Fang/actions/runs/51967054993).
Its complete fresh legacy/owned/stock Axum proof/image/qualification evidence
is not replaced. At that run's qualified 1k/4k offered RPS the peak RSS
of legacy was 4.715/5.025 MiB, owned FIFO 4.990/5.229 MiB and Axum
12.750/13.158 MiB. Higher cells were refused; the observed 8k private
anonymous memory after drain motivates this diagnosis, not a crossover,
memory leak or higher-rate comparison claim.

This separate branch asks a narrower question: does the bounded
application FIFO retain queue storage, and what producer progress and
passive process mapping observations coincide with it? It is not a
production change or an allocator attribution. No `src/`, public API,
HTTP worker, proof, charge-refund, response, scheduler, compiler,
dependency or default setting is modified.

## Exact images

Fresh identical strict O3 proof/no-fallback/no-axiom-ledger builds must
reproduce the old legacy image (600704 bytes, SHA-256
`ee6b90beebc85e2eca2e8422c38cebcdcea9a436317291e3e56eaceeb659dff5`),
owned image (610608 bytes,
`3c5214738bd7a2ecbffde71742a924a47e8c60ca7e7a675b8e104a97af21feb8`)
and common Go1.26.12 200us precision client (5964635 bytes,
`4c9f6e610153aca0b9a7fb866ed712f2285176ace3eb387c911fdbbb7bb8aa93`).
Fang source revisions remain
`fc496a7f169ca639ddc6504baed5336853015b64` and
`a0f1d3e39a83a2166fac3fb3bda1da8a60331d96`.
The actual new observed executable is a distinct proof-bound diagnostic
fixture linked to the exact second revision. Its literal fixture bytes
are independently pinned; the original strict graph and all 68 actual
graph corruption controls, compiler/standard library/linked Fang proof,
verdict and physical published ELF equality are unchanged. Only the new
fixture role is admitted and only for the exact existing owned revision.
The original uninstrumented U images are still required byte-for-byte.

## Fixed prospective schedule

Same original loopback wire fixture: 64 server workers, 1024 connection
queue, 512 clients, batch16, alternating immediate plaintext and one JSON
completion delayed 20 ms. The same pinned client, no generator retune,
unpaced readiness/warmup and fixed offered 1k/4k/8k. Same host, 4 logical
CPUs, disjoint complete physical core groups 2+2, full verified quota,
original exact clean child environment. The hosted supervisor records
the actual init and newly created named network namespace IDs, requires
the private namespace to differ from init, validates the only interface
is UP loopback and both main IPv4/IPv6 route lists are empty, and refuses
a root or wrong UID/GID or any permitted/effective/ambient capability.
The actual supervisor and live server namespace/credential/capability
witnesses match at readiness, around the complete unpaced/mixed warmup,
at both measured TCP window boundaries and after the final observations.
These endpoint checks happen outside the measured CPU/TCP windows, not
inside U0/I0 request execution. The pinned client inherits the same
namespace and unprivileged fixed environment; no additional timed client
proc inspection is claimed. Setup and cleanup receipts bind the exact
owner event and fresh run. The trap requires named namespace removal,
and a separate outside-namespace verification binds both receipts to
the completed retained diagnostic report and verifies the name is absent.
TCP counters therefore refer to this private measurement namespace, not
the host-wide namespace. No new stock Axum build or cross-system ranking.

Three new-role names of server image in six diagnostic arms:

| Arm | Image | Active passive maps | Application queue request |
| --- | --- | --- | --- |
| base-U0 | original legacy | no | no |
| owned-U0 | original owned | no | no |
| observed-I0 | new observed fixture | no | no |
| base-U1 | original legacy | six phases | no |
| owned-U1 | original owned | six phases | no |
| observed-I1 | new observed fixture | six phases | fixed six requests |

Two complete same-rate mirrored blocks including every arm, reverse
cell order, one process and distinct physical binary copy per row
(36 predeclared rows). No retries, rate adjustment or outlier filtering.
All rows and raw ordered request/pacing arrays are retained. The U0/I0
pair measures diagnostic-code overhead without an active proc observer;
U0/U1 compares passive process observation; I0/I1 adds proc observation
and the fixed owner command; U1/I1 is their combined diagnostic difference.
Same process CPU and TCP window endpoints and verified wire/tails for all.
For 1k/4k only, two **descriptive** paired overhead observations are
reported when all 12 rows of the whole rate pass every fixed eligibility
condition. Original exact rate minimum, server/client headroom, per-class
late/blocked tail and TCP delta0 remain; unpaced readiness/warmup also
retains a stricter TCP-noise flag. No p-values or performance acceptance
from two pairs. 8k is diagnostically attempted but **never** ranked or
used for overhead comparison, even if a fresh row happens to be clean.

## Application-side observation

The observed fixture adds bounded counters under the existing coordinator
queue lock (submitted, taken, high-water and snapshot len/cap); one atomic
stores successful publish count and last producer checkpoint. Actual
compiler size/alignment of Job and CompletionSender and size of Response
are emitted as bounded scalars. No extra collection, per-request clock,
per-request log, new lock in the queue path, raw memory or credentials.
The exact original producer sets the same status, content type, appends
the same 27 bytes and invokes publish; checkpoints are after each
successful operation. The original queue cap remains 1023 queued plus
one coordinator job. The diagnostic total-counter cap of one million is
well above the exact finite cohort. The separate image deliberately
incurs these observation costs; never use I for original performance.

Only the original control thread accepts one-byte S commands (six maximum)
through its already-owned stdin pipe; EOF with zero or exactly six
commands closes normally. Invalid command streams refuse. The supervisor
has a 500 ms per-command deadline, exact monotone sequence and bounded
ASCII line with 16 numeric fields, same live process/executable/start
identity on both sides, no arbitrary command/path, no output during
request processing except after that control command. Queue fields
are copied under lock, output after unlocking. No memory-map inspection
inside Fang, no new FFI or allocator hook. The fixed receipt is replayed
against the complete stdout. Client window and map read are sequential
observations, not atomic with the FIFO.

A queued producer has no initialized Response body before finish in this
exact fixture. The app checkpoint4 says append succeeded: publication
might already be moving the data into the Cell. It is not a live current
owner count. Taken minus successfully finished may transiently count
an operation whose sender has already been consumed. The producer's
successful publish does **not** release the last charge, finish socket
write, or prove that no receiver remains. Accordingly actual internal
charge count/bytes, Cell/Pending state, body/header/wire allocator
capacities and precise physical ownership remain unavailable. A queue
capacity times actual Job type size is requested slot storage, not
allocated size-class, initialized bytes or resident pages. The separate
known body-length checkpoint and cumulative successfully published bytes
are explicitly distinguished from storage. At quiescent one-second
observation the exact observed app FIFO must be empty and the expected
mixed delayed producer count must reconcile submitted=taken=finished.
No internal barrier, queue-shrink or all-owner-freed assertion is implied.

## Passive memory and interpretation

Existing bounded procfs logic at idle, post-warm, two fixed active
client-process offsets, after drain and quiescent1s; no active snapshots
for U0/I0. It records process RSS/HWM, PSS/Private_Dirty, mutually
exclusive sanitized anonymous/file/stack label categories; raw map SHA
and sanitized per-VMA metrics, no raw addresses, paths or stack pointers.
Sampled unique VMAs containing readable stopped-in-syscall thread stack
pointers are nonexclusive and can include TLS/other data; unknown
coverage is not zero. FD categories including timerfd/eventfd and
sockets are not exact charged or queued ownership. The owner command
precedes the I1 process maps, with separate brackets; they are not
simultaneous observations. The observer remains an unpinned supervisor
on the four visible logical CPUs; U1/I1 differences include its combined
contention/observation cost and are not a pure kernel or production
overhead isolation. Bounded replay verifies raw class timings,
TCP and CPU windows, whole-cell eligibility, queue invariants, map
category arithmetic, stdout provenance and exact images.

The pinned Rattle heap is thread-local and can retain remotely freed
small blocks and empty pages. The fixture FIFO backing buffer grows
by doubling and pop does not shrink. These source facts are hypotheses
to test, not either a leak or a proven RSS mechanism. No production
`release_kept`, allocator substitution, shrinking of queue/stack,
madvise, unproved early refund or automatic optimization selection.
A future separate one-factor empty-queue shrink or per-participating-
thread trim experiment requires a verified actual all-owner-inactive
barrier, separate reviewed source and fresh U controls. Do not mix it
with this first passive observation or claim causal attribution from
an ordinary queue capacity or passive stack mapping.

This is an isolated GitHub-hosted CI-only research branch, not an
ordinary PR or a merge candidate.
