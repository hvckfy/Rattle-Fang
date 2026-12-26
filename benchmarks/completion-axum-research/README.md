# Exact #531 completion comparison against stock Axum

**Research only. Never merge this branch or treat its results as #531 merge clearance.**
No Fang runtime, API, compiler, proofs, stock Axum source, Cargo lock, or production
client is changed. This research is independent of #531 integration, which uses
separate fresh acceptance evidence. The study does not choose a memory/performance
tradeoff, replace any existing proof gate, or provide merge clearance.

## Exact three systems

- Legacy Fang: `fc496a7f169ca639ddc6504baed5336853015b64`, tree
  `8d8cdfe761bae0f9c159d08914b3f3b0d824e72c`, stock
  `benchmarks/fang_server.rt`, legacy per-request deferred timerfd.
- Owned completion Fang: original #531
  `a0f1d3e39a83a2166fac3fb3bda1da8a60331d96`, tree
  `f816f5654525a1aa260813c51e697e481501ec19`, previous exact
  `owned_server.rt` (SHA-256 `330dae71ba5dca38774320ace829f6e3dad45a0c7fa7de72bb4bec499e298568`):
  bounded owned completion through its one FIFO timer coordinator. Both Fang
  arms use 64 workers, `--deferred --wait-ms=20 --mixed`.
- Stock Axum 0.8.9/Tokio: original `benchmarks/axum` five-file tree in both
  immutable revisions, Rust 1.100.1 minimal, `cargo build --release --locked`
  and `cargo tree --locked`. The unmodified server accepts only
  `--wait-ms=20 --mixed` for this path. There is no Fang-specific flag or
  altered Tokio scheduler. Both original stock fixture and lock are pinned.

All three fixtures have a loopback listener with backlog 4096, immediate
`GET /plaintext` and artificial 20 ms `GET /json`, same status, payload,
headers and connection policy checked by the same client. Their timer/coordinator
implementations are deliberately not the same; this is a full fixture comparison,
not an isolated scheduler comparison, real database workload, or production
authorization/sync claim.

## Predeclared method

In one hosted Ubuntu 24.04 job and a fresh isolated network namespace: same
128 clients, alternating class by exact (worker + request) parity, 16,384
validated requests, 16 requests per connection, fixed offered 1,000 or 4,000
requests/s. Readiness and warmup use the pinned ordinary harness before every
sample. No unpaced, default HTTP/1, or saturation claim.

Place two visible logical CPUs on each side with no physical core shared by the
server and client; retain physical package/core IDs, actual taskset mask probes,
host/topology and available cgroup quota metadata. This is not a claim of four
independent physical cores on SMT hosts. Each measured command uses the exact
pinned taskset implementation and a minimal child environment. No ambient CI
token is passed to the three servers or client.

Use one exact source-reviewed 200 us final monotonic precision transform of
the original Go client for **all** arms. Its due times, request parity, heartbeat,
accounting, validation, and raw arrays remain unchanged. The source transform,
real Go test terminal, actual client binary and exact source pins must bind
before sampling. This is a new controlled generator method, not the older
historical measurements. It is not assumed to be eligible until prequalification.

Prequalify with two separate physical copies of the old legacy image, both
cells, two repetitions: 8 exact old A/A rows. No candidate/Axum comparison
begins if qualification is incomplete, any wire/process error, any rate miss,
generator limit or namespace TCP noise occurs. No retry, alternative rate,
adaptive load or selective rejection is permitted.

Six arms (base-1, owned-1, axum-1, base-2, owned-2, axum-2) use distinct fresh
image copies for each block, identical within each system. Six balanced Williams
orders per cell (every arm in every position and every ordered adjacency once),
rotating the two cells. 72 exact comparison samples. Images and masks are
checked before/after blocks, and server/client SHA/size/inode association is
retained per sample.

A complete cell must have every arm in every block with valid ordered fast/wait
partitions, entire phase/request/connection rosters, actual exchange wait at
least 19 ms even after subtracting blocked/late/dial time, heartbeat coverage,
zero raw errors, zero observed TCP counter changes, achieved rate at least 99%,
client CPU share below 90%, and overall **and each class's** slowest-percent
late-send share below 50%. Class-level late flags stop even if hidden in the
global waiting tail. The raw per-class through-drain rates are not capped
in-window rates, and class-specific CPU or RSS is not inferred.

Retain raw due-relative latency, blocked/late/dial/heartbeat arrays and exact
fast/wait partition, actual rates, class-specific exchange and P50/P95/P99/P99.9,
whole-server CPU per request and process peak VmHWM, client CPU and aggregate
server thread context-switch deltas. CPU spans the entire client subprocess;
RSS includes readiness/warmup and excludes kernel/client memory. Context-switch
difference is a process-thread aggregate diagnostic, not scheduler attribution.

Only complete eligible cells emit absolute arm medians and paired log-ratio
95% intervals across six blocks: owned/base, owned/Axum, base/Axum and the three
within-system duplicate contrasts. These are exploratory intervals; no automatic
winner or equivalence claim. Any refused cell retains raw evidence with no
aggregate medians or paired intervals. The run is not globally complete unless
both cells pass. No automatic retry.

## Strict build and evidence

Both unchanged Fang revisions use identical explicit O3, proof-enabled,
`fallback=False`, empty declared-axiom strict fixture build rules. Reuse the
previously reviewed #528-derived exact linked source/stdlib/typing/theorem/
contract/body/verdict/producer graph checker, 68 actual corrupt controls per
fixture, pinned compiler and logical inputs, and materialized verdict/publication
ELF byte equality with installed image. Sanitized graph projections and actual
ELF witnesses permit independent replay. Strict link evidence is not a proof of
all runtime, kernel or timing behavior. The original #531 already has separate
historical 308-name proof/native/mutation evidence on the exact candidate; this
comparison does not repeat those unchanged full production acceptance gates or
make a claim about their current-base merge status.

Axum has independent stock source/lock, actual pinned Rust/Cargo and successful
locked release/tree logs, and native ELF / installed byte equality. Axum is
not claimed to have Rattle proofs. The two measured Fang fixture families are
different by design. Every build and test occurs only through the dedicated
owner-only GitHub CI, not a local project execution.

The old 51890347677 mixed run has no Axum and used the old generator. The old
51850614908 routine run compares default HTTP/1, not opt-in completion. Neither
is pooled with or treated as a direct paired comparator for this design.

The workflow is a private source-only proposal until independently reviewed
and authorized for publication. The dedicated branch must first exist at the
exact original #531 commit, then advance nonforce to one direct child with the
reviewed research-only source tree. No rerun or arbitrary branch requested by
untrusted input; no changes to master, ordinary CI, contributor PRs, or #531.
