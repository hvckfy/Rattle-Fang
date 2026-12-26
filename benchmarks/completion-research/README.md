# #531 owned completion research (never merge)

Exact base `fc496a7f169ca639ddc6504baed5336853015b64`, exact candidate
`a0f1d3e39a83a2166fac3fb3bda1da8a60331d96`, compiler
`3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1, Ubuntu 24.04.
This research-only source must be exactly two commits above that candidate,
on `bench/531-owned-completion-research` (append-only original research
commit `6f7927bba06cc7ce6e905d1aecabc9faa12a00c0` followed by its checker
correction). It intentionally replaces the
already-registered controlled-benchmark workflow on the research branch
only so it can be dispatched. Do not merge any research commit or alter
master or the active #531. It does not replace the ordinary H1 A/A/A/B,
native fault/proof, API, source archive, consumer, or package gates.
Use hosted CI only. No local execution of fixtures or benchmarks.

## What is compared

The base binary compiles the original pinned `benchmarks/fang_server.rt`
without source changes, with the same O3 / no-fallback build rule as the
candidate. The old `--mixed --deferred --wait-ms=20` fixture uses
`Response::defer_after` with its existing body-only callback/timerfd.
The candidate binary calls the new opt-in route and actual listener APIs
`add_pattern_with_completion` and `run_concurrent_with_completion`.
Every JSON completion chooses Status::Ok, application/json and the same
27-byte JSON body. Plaintext is the same ordinary fast handler. The existing
pinned Go client checks HTTP/1.1, status 200, exact content type, Content-Length,
exact body, and connection-close semantics for **each** response. Both
servers use the same fixed 64 workers, queue capacity 1024, default listen
backlog, keep-alive request cap 100, and client batch 16. The client alternates
fast plaintext and JSON per worker; no silent retries or replacements.

The 20 ms **candidate** uses a benchmark-only application-owned bounded
FIFO queue (up to 1023 queued plus one active; framework own cap 1024;
logical initialized-byte reservation 16,566 per allowed owner, total
16,963,584 bytes). One extra producer-coordinator
thread sleeps until the earliest uniform-delay job is due; it publishes
the moved sender, and never sleeps on a network worker. The **base** uses
its native timer mechanism, not this application queue. The scheduler,
timer start/admission granularity, publication path, extra thread and
result ownership overhead therefore differ. This is intentionally an
end-to-end application waiting-profile comparison, **not** an isolated
framework scheduler claim and not evidence for actual DB/KDF, security,
scheduler implementation, maximum throughput or all async workloads.

At zero delay the candidate directly publishes in the admitted route,
the base's original fixture returns ordinary JSON (it bypasses deferred
mode when wait_ms is zero). The zero-delay mixed cell is thus an
"opt-in completion vs ordinary response" overhead control, not a second
comparison of equivalent delayed scheduling. Fast-only is a configured
candidate ordinary-route control; it does not exercise completion.
Neither control is an apples-to-apples scheduler isolation experiment.
The producer uses no new dependencies, FFI, or per-request threads.

## Predeclared design and interpretation

Four visible logical CPUs required, with the same fixed 2+2 process
affinity (first two server, last two client; no physical-core claim).
128 concurrent sequential clients, 16,384 measured requests per sample,
ordinary readiness and warm-up before the timed window, 8 balanced
repetitions, four copies (base-1 and base-2 byte-identical; head-1 and
head-2 byte-identical). Each Williams-square row occurs twice; cells rotate
positions across repetitions but cross-cell transitions are not balanced.
A single run contains 128 measured samples, not 128 independent runner
observations. The client metadata reports GOMAXPROCS=2, matching its pinned
logical CPU partition; `cpu_affinity` is the overall four-CPU runner mask.

| Cell | Offered requests/s | Workload | Intent |
| --- | ---: | --- | --- |
| mixed-20-low | 1,000 | alternating plaintext / delayed JSON | end-to-end fixed wait |
| mixed-20-high | 4,000 | alternating plaintext / delayed JSON | higher offered load |
| mixed-zero | 4,000 | alternating plaintext / immediate JSON result | completion-without-external-delay control |
| fast-only | 4,000 | plaintext | configured ordinary-route control |

Every delayed mixed sample must contain 8,192 fast and 8,192 waiting
requests whose union exactly equals the raw full-latency population.
The waiting minimum must be >=19 ms for 20 ms cells: an accidentally
immediate response does not pass. Use the existing offered-rate generator
with raw due-to-validated latency, blocked/late/dial components, heartbeat,
client CPU and rate diagnostics; retain all errors, unattempted counts
and logs. Do not retry until green. If a cell misses the rate (<99%) or
the client is flagged limited by existing calibration, report it as
inconclusive rather than claiming server tail/capacity changes. If a
new independently reviewed repeat is needed, preserve the original result.

The runner reports absolute RPS, process CPU/request and plan-lifetime
RSS HWM, plus P50, P95, P99 and P99.9 of the overall, fast, and waiting
populations separately. CPU/RSS are process counts and cannot be allocated
to individual request classes by this benchmark. RSS includes allocator /
startup / warm-up residency and the research coordinator, not a physical
memory proof. A/A and paired A/B log-ratio 95% t intervals per cell use
eight paired values from this one runner. An interval missing zero
alone is not proof of a server defect or improvement. Review alongside
both identical-binary A/A contrasts, achieved rate, and raw latency
components; repeat independent runs if necessary. There is deliberately
no automated performance-clearance threshold.

## Hosted dispatch (after independent static review, with authorization)

Do not add this workflow to master. The existing filename
`controlled-benchmark.yml` is registered on master; the research
branch replaces only its own copy. Verify the correction commit has exactly
one parent (the original research commit), that parent has exactly one
parent (the pinned candidate), and the cumulative six intended paths plus
exactly the four checker/documentation/workflow correction paths,
then dispatch on the research branch with the exact pins:

```bash
gh workflow run controlled-benchmark.yml --repo hvckfy/Rattle-Fang \
  --ref bench/531-owned-completion-research \
  -f base=fc496a7f169ca639ddc6504baed5336853015b64 \
  -f head=a0f1d3e39a83a2166fac3fb3bda1da8a60331d96
```

If GitHub does not resolve the branch workflow (rather than the default
workflow), stop and inspect before dispatching again; no master changes
are implied. Verify actual new workflow name and hosted run's exact
research head/branch and input pair. On a correct run, checkout and
build snapshots retain the original core files. A separate untracked
fixture module uses the pinned standard library read-only cache and
declares `o3=True, fallback=False`; the unique original `server.rt` artifact
must be the root input and final argv of its own `RattleBodies` and
`RattleTheorem`, producing the exact fixture `.rtb` and `.theorem`. The
verdict must consume both IDs with the correct body/theorem command roles,
require no fallback, O3 and no axiom ledger; the exact `RattlePublish`
action consumes that verdict alone with byte-equal materialization. The
record binds the fixture root/body/theorem/verdict/published identities and
SHA-256. This scoped check does not re-audit every Fang/library dependency
or replace the full proof chain accepted for the original #531. The raw
source-to-verdict action graph is validated in CI; the finite negative
controls specifically drop/replace source artifacts and command roles.
The first hosted attempt `51872742620` stopped after the strict base build:
the initial checker rejected standard upstream slicing/omitted-module flags
by applying an application-only rule to all actions. The correction only
recognizes the seven exact canonical pinned Rattle standard-library targets
and their precise theorem, typing, and unsliced test theorem outputs, fixed
module lists, source/input bindings and flags. No such flags are permitted
on Fang, the root fixture, or unrelated actions. This matches the actual
retained #528 graph evidence (artifact `17853342619`) and the exact upstream
BUILD/proof rules, not a new proof waiver. It examines expanded parameter
files and keeps bounded, structured flag counts/known role labels even on
refusal. The raw graph itself is not uploaded; kept receipt records its
hash immediately after aquery. No arbitrary argv values or environment
strings are retained by the flag diagnostic. The native
program binary is not distributed, but its SHA-256 binds both actual
identical copies and all samples. All CI tests use hosted runners.
