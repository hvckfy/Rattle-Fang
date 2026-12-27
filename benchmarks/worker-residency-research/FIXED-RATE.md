# Private fixed 1600/s synchronous 20 ms qualification (do not merge)

This is qualification only, not a memory/throughput comparison or production
change. The previously published closed-loop worker activity and idle research
refs are not modified, and their data is never pooled with this experiment.
The prior exact active stagger run 52022080061 at b6a211673f811d2ff732b42383ca28f0cee42b24
ran all twelve rows. Six zero-delay rows individually passed; all six 20 ms
rows refused because of retransmissions during either warmup or measurement,
with zero wire request errors and verified cleanup. It did not qualify an
active comparison. The idle-only evidence remains its own separate scope.

## Workload

The strict original benchmark-only fixture's 20 ms ordinary worker path
uses synchronous thread::sleep, not completion/deferred. A's 64-worker
handler-only ceiling is 64 / .020 = 3200 requests/s before overhead; 1600/s
is a predeclared 50% ideal-demand profile, not a measured capacity. There
are 1024 client ordinals, each sequential with at most one client-side
connection; this is neither 1024 simultaneous requests nor proof of
server-accepted socket count, worker occupancy, or kernel memory.
Geometries A=(64 workers,1024 queue), B=(1024,64), C=(1024,1024), same fixture
and same two whole physical-core groups (2+2 logical CPUs) on one host.
Six fresh namespace rows, CBA then ABC, all wait=20 ms. Fixed original
readiness 1/1/1 unpaced. Warmup 1024*4 and measured 1024*64 at 1600/s,
original fixed-rate nominal batch16 and firstBatch worker rotation.
Exact warmup 1216 connections, measured 5056, 1024 initial sockets each
phase. All six success: 417798 wire requests. No rate ladder, fallback,
retry, ranking, partial comparison, or zero-delay substitution.

## Client source and owned setup

The original benchmarks/client/main.go and normal build remain untouched.
The separately materialized private fixed_client.go copy preserves the
original fixed-rate schedule, wire exchange, single-connection worker,
reconnect rotation, heartbeat and aggregate array order. Unlike the
historical fixed-rate preconnect burst, a single setup owner makes one
dial at a time, nominal 2 ms ordinal start and actual at least 1 ms gap;
one attempt, bounded dial/whole setup, no catchup burst. All 1024 acquired
sockets remain exclusively held before the all-workers-ready barrier.
Working heartbeat and waiting workers precede READY; two dedicated
nonblocking FIFO ends carry exactly one READY and one GO token each
with writer close/EOF, exact live process/pipe identities, no network
write until GO; child CPU and expiration baseline after GO, then one
monotonic origin and release. On partial failure close all untransferred
sockets, no alternative workload. Preopened sockets enter original worker
connection count exactly once. The initial request's private witness
records a monotonic timestamp immediately before the existing WriteString,
refusing any first-write age >=4 s from dial start (ordinary 5 s first
accept/read and idle timeout unchanged). Only fixed safe projected timing
metadata, no raw network addresses, arbitrary errors, proc task IDs or
environment; unsafe malformed output retained hash/size only. The new
private client image is not the original readiness image. Exact copied
source, original tests and new hosted finite controls, actual pinned Go
toolchain and physical binary identity recorded.

## Eligibility and evidence

Fresh exact native293 roster/actual test.log, no fallback/zero axioms,
fresh exchange, strict no-fallback O3 source/graph/proof/verdict/publication
and original server/readiness byte identities remain mandatory. Existing
P0/P1/P2/P3, worker/FD/optional pages/actual owned server process and
namespace calibration retained, and all cleanup gates preserved. PID-
specific wait4 and pidfd own each actual fixed-client process, no unrelated
child CPU charge. Server clock upper/inner share strictly <70%, client
inner post-GO share and separate whole Popen/reap share each <90%.
Exact achieved >=99%, existing heartbeat coverage and late fraction <50%
of the stable worker-major slowest floor(1%) (40/655), positive complete
integer arrays, all blocked zero, adjusted residual >=19 ms (not server
execution proof). Reconnect positions exact; half-open due-to-validation
client outstanding sweep <=48, simultaneous ends before starts, terminal
zero. This is a conservative client-demand screen, not proof of actual
worker or socket occupancy. Parent captures server CPU/TCP before GO
and after exact child reap outside actual schedule, P2 starts within
0.5 s, and 6 s quiet observation unchanged. Entire isolated namespace
selected TCP counters must be absolute zero before and after each
calibration/readiness/preconnect/GO/schedule/quiet/owned cleanup.
All actual rows, failures, raw safe data and independent replay retained;
no weakened counter or timeout gate, no nonempty/unreadable namespace
detach or arbitrary kill. Final summary complete only if all six exact
rows passed and host profiles match, comparison always null. A successful
qualification would justify **separate** preregistered active research;
not an active residency, speed, Axum or stack-size result.

Workflow is a separate owner-push research ref from the pinned historical
parent, never run in a fork/PR/dispatch, never merge it or use a
self-hosted runner. Hosted finite controls must pass before measurement.
