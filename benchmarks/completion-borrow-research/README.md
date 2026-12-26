# Receiver borrow-only research (#553 / #531)

**Research branch only. Never merge its workflow or fixtures.**

This focused experiment compares the exact prior owned completion implementation
at `a0f1d3e39a83a2166fac3fb3bda1da8a60331d96` against its one-parent
borrow-only variant (tree `0ffab2591be8ebf5e3bb7979355ab875ee7571e0`).
The only production difference is removing a temporary Arc reference count
increment/decrement in `Receiver::take_after_event`. Two new native fault
tests and the exact native roster update are in that variant. The research
commit has no production changes; it is deliberately not a merge candidate.

## Gates in order

1. Require one exact owner push from the existing research ref at
   `e97a2e85addfd9c55bcd059d4d36ecf19e3248cd`, with no force/retry. Verify
   the exact three-commit ancestry and immutable code/research trees, both
   exact deltas and pinned source hashes. The clone candidate remains
   `a7973e940f6c4518e422c6566235e6082da85652`.
   The previous focused run 51904871533 refused the production PR-only
   synthetic shard envelope before executing any proof/native build. The
   production envelope also intentionally pins the prior 308-name serving
   roster, whereas this clone has 310. The research-only helper derives an
   exact owner-push, clone310 synthetic expectation and invokes the unchanged
   pinned fixture function (67 rejection controls). It never spoofs the
   event, modifies the production shard or claims actual mutation execution.
2. On the candidate code commit alone, build the production theorem and native
   protocol harness with the pinned Rattle/Bazel toolchain. Check actual
   linked proof graph, strict no-fallback/no-axiom verdict, identical native
   publication bytes and exact materialized test-list/all 310 native successes.
   Require both new fault tests, and all prior ownership, cancellation and
   readiness cases. Run the existing fresh loopback exchange test separately.
   Preserve scrubbed native/graph receipts linked to the separate synthetic
   envelope, and a bounded fixed phase receipt on success or failure. This
   is a focused positive gate;
   **all existing exact mutation, public API, trusted CI and other #531 merge
   gates remain mandatory before eventual integration**.
3. On the same hosted runner, build four strict O3 proof-bound binaries, each
   in a fresh symmetric scratch recipe using the same crate and explicit
   proved/no-fallback/no-axiom configuration. Reuse #528's exact strict graph
   checker (source head 3ab18c593ac6c40169994b66d842138d3e077cfb). The source
   checker differs only for these fixed fixture-family bytes and exact client
   pins. Require the complete configured Fang source/interface/body/contracts/
   theorem/typing dependency, all seven standard runtime crates, exact pinned
   compiler Genrule and checked 42-root logic chain, and actual physical
   source and generated call-table identity. Bind real verdict/publication
   bytes to each installed image. All 68 graph corruptions on each actual
   graph must reject; retained scrubbed graph must replay exactly. Keep
   actual ELF images and source/graph/image receipts separately per arm.
   Use the unchanged reviewed Go client and fresh client tests. No sampling
   before the focused proof/native gate and all four full strict graphs.
   The exact reused #528 verifier passed its own build-only hosted run
   51791228961 (job 160112830020, proof companion artifact 17853342619).
   This new hosted run must establish actual graph acceptance on all four
   current images; nothing is inferred from that earlier source pair.
4. Use disjoint 2+2 logical CPU sets that share no physical core; record actual
   topology, binary SHA, fixture source SHA, run identity, rates, flags, raw
   phase arrays and individual cells. Keep all 128 predeclared samples in
   fixed order (eight repetitions, four arms in a balanced square, two
   ordinary and two owned cells). No rerun or substitution within the job.

| Cell | Identical workload on both revisions | Client count | Requests/sample | Offered rate |
| --- | --- | ---: | ---: | ---: |
| default-plaintext | Ordinary plaintext keep-alive | 16 | 65536 | closed-loop |
| default-json | Ordinary JSON keep-alive | 16 | 65536 | closed-loop |
| owned-20-low | Fast plaintext / 20 ms owned JSON completion | 128 | 16384 | 1000/s |
| owned-20-high | Fast plaintext / 20 ms owned JSON completion | 128 | 16384 | 4000/s |

Both ordinary controls use the same fixed default listener and 64-worker
configuration. Both owned variants use the exact same bounded FIFO scheduler
and true owned route. Compare old-owned versus new-owned, not old direct
zero-delay bypass versus owned. There is no zero-bypass control in this run.

Compute RPS, server CPU/request, process peak RSS, client CPU and aggregate
context switches/request, all/fast/delayed p50/p95/p99/p99.9 and counts.
Use A/A old-copy and new-copy calibration and A/B within each cell. The
ordinary client CPU observes the whole measured client subprocess; paced
owned load uses the existing raw scheduled CPU and generator headroom rules.
If any arm misses the offered rate, is client-limited or has TCP noise, keep
all evidence but do not publish paired intervals for that cell. Invalid wire
counts, wrong fixed rate, missing counters or wrong identity also refuse
comparison. Never treat missing values as zeros.

A complete unflagged sample set is only **measured-review-required**, not
automatic performance approval. Independent inspection of exact raw artifacts,
noise/intervals and practical CPU/latency/RSS magnitude remains necessary.
The two ordinary cells are a focused control, not a substitute for the full
ordinary H1 gate. Prior #553 mixed research run 51890347677 deliberately
compared different zero-delay semantics; its large zero-delay CPU result is
not the mechanism this variant establishes. No universal server performance
or scheduler claim. This research is independent of the deferred #536 RSS
optimization and never weakens the #531 correctness requirements.
