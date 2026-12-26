# Preboxed completion research (#553 / #531)

**Research branch only. Never merge its workflow or fixtures.**

This focused experiment compares the exact prior owned completion implementation
at `a0f1d3e39a83a2166fac3fb3bda1da8a60331d96` against its one-parent
preboxed allocation variant `fb1c2747c55758ffe22da078b0c3b664ea9723cd`
(tree `9f1359606db1e8da7b7b15eea301cd4ad3452d42`). The sole production
work-reduction change constructs the final private pending Box at dispatch
instead of allocating a Reply Box and reboxing it at park. It moves the same
owner into the actual parked lease or release path; it does not change
receiver reference counts, Busy reboxing, wire/charge lifetime, readiness,
timers, budgets, or public APIs. Two extra native tests and corresponding
exact roster adjustments are part of the candidate. The research commit
contains no production changes and must not be merged.

## Gates in order

1. Require one exact owner push from the separately created research branch
   `bench/553-preboxed-completion-research` at the exact candidate commit
   above. Verify the research commit is its sole one-parent successor,
   candidate's sole parent is the exact prior base, both immutable trees,
   exact five-path candidate delta, exact research-only file roster and
   source hashes. Reject force, creation, deletion and retries. The production
   shard still admits only PR/dispatch; the research helper derives an
   exact owner-push, preboxed 310-name synthetic expectation and calls the
   pinned fixture function (67 rejection controls). It never spoofs a PR
   event, changes the candidate shard or claims actual mutation execution.
2. On the candidate code commit alone, build the production theorem and
   native protocol harness with pinned Rattle/Bazel. Check actual linked
   proof graph, strict no-fallback/no-axiom verdict, identical native
   publication bytes, exact materialized test-list/all 310 native successes
   including both new preboxed owner tests (not the older clone tests).
   Require all prior ownership, cancellation and readiness cases, and the
   existing separate fresh loopback exchange test. Keep strict proof/graph
   receipts and a bounded fixed phase receipt on success or failure.
   This is a focused positive gate; **all existing exact mutation, public
   API, trusted CI and other #531 merge gates remain mandatory before eventual
   integration**.
3. On the same hosted runner, build four strict O3 proof-bound binaries using
   symmetric fresh scratch recipes, same crate and explicit proved/no-fallback/
   no-axiom configuration. Reuse the exact #528 strict graph verifier and
   source/fixture binding previously validated on #553 clone research
   (run 51913047345, artifact 17900863509). Require the complete configured
   Fang source/interface/body/contracts/theorem/typing dependency, all seven
   standard runtime crates, exact pinned compiler Genrule and checked 42-root
   logic chain, and actual physical source and generated call-table identity.
   Bind actual verdict/publication bytes to each installed image. All 68 graph
   corruptions on each actual graph must reject; retained projection must
   replay exactly. Keep actual ELF images and separate source/graph/image
   receipts. Use the unchanged reviewed Go client and fresh client tests.
   No sampling before the focused actual proof/native gate, fresh exchange and
   all four full strict graphs. Prior results never imply current acceptance.
4. Use disjoint 2+2 logical CPU sets that share no physical core; record actual
   topology, binary and fixture source SHA, run identity, rates, flags, raw
   phase arrays and individual cells. Keep all 128 predeclared samples in
   fixed order (eight repetitions, four arms in a balanced Williams square,
   two ordinary and two owned cells). No rerun, filtering or rate adjustment.

| Cell | Identical workload on both revisions | Client count | Requests/sample | Offered rate |
| --- | --- | ---: | ---: | ---: |
| default-plaintext | Ordinary plaintext keep-alive | 16 | 65536 | 14000/s |
| default-json | Ordinary JSON keep-alive | 16 | 65536 | 14000/s |
| owned-20-low | Fast plaintext / 20 ms owned JSON completion | 128 | 16384 | 1000/s |
| owned-20-high | Fast plaintext / 20 ms owned JSON completion | 128 | 16384 | 4000/s |

Both ordinary cells use the same fixed default listener and 64-worker
configuration. The 14k fixed load was selected before measurement to provide
generator headroom; earlier #553 clone run used closed-loop ordinary cells
and refused intervals because of actual client CPU and TCP noise. No claim
that this rate is guaranteed clean, no comparing new ordinary paced results
with old unpaced measurements, and no substituting these focused cells for
the full ordinary H1 or peak-capacity gate. All four measured cells use the
same pinned paced request-generator rules; readiness/warmup are unpaced.

Both owned variants use the exact same bounded FIFO scheduler, true owned
route, 20 ms delay and rates. Compare old-owned versus new-owned; there
is no old direct zero-delay bypass, no differing scheduler and no combination
with the prior clone-removal variant (which showed no material performance
benefit in the two eligible owned cells).

Measure RPS, server CPU/request, process peak RSS, client CPU and aggregate
context switches/request, all/fast/delayed p50/p95/p99/p99.9 and counts.
Use A/A old-copy and new-copy calibration and A/B within each cell. The
paced client CPU uses raw scheduled CPU, with exact unchanged achieved rate
at least 99%, client CPU below 90% and late sends below 50% of slowest-tail
latency. Any TCP counter delta, missed rate or client flag prohibits paired
intervals for the entire cell; retain all evidence without rerun or selection.
Wrong identity, invalid wire counts, missing counters or malformed heartbeat
also refuse comparison. Never treat missing values as zeros.

A complete unflagged sample set is only **measured-review-required**, not
automatic performance approval. Exact raw artifacts, A/A noise and practical
CPU/latency/RSS magnitude need independent inspection. No universal server
performance, mechanism or scheduler claim. This research is independent of
deferred #536 RSS optimization and does not weaken #531 acceptance.
