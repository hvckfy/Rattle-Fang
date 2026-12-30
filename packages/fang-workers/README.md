# Fang workers: bounded job queue and running accounting (experimental)

The standalone, optional [application executor slices (#669)](https://github.com/hvckfy/Rattle-Fang/issues/669) provide an owned FIFO for application jobs and a source candidate for separate local running accounting. The package does not depend on Fang core, HTTP, TLS, a process interface, a scheduler, job-specific policy or a new foreign library. Nothing is enabled in the ordinary framework. The initial queue's [hosted library and native test job](https://github.com/hvckfy/Rattle-Fang/actions/runs/52443874943) passed; exact hosted verification of the running extension remains required.

## Admission

Choose a maximum queued count from 1 to 1,024 and a caller-defined total queued cost from zero to the maximum unsigned 64-bit value. An invalid count is refused at construction. Each submission supplies the owned job and its cost. Acceptance appends the job at the back. A refusal returns the same job, original cost and reason: `Closed`, `Full`, or `CostLimit`, checked in that order. Neither a refused submission nor an empty removal changes queued count or cost. A refusal increments one saturating counter.

A cost can express bytes, weighted logical work units, or another application-defined quantity. Keep the same definition for every job admitted to one queue. Zero-cost jobs are allowed, including in a zero-budget queue, but still spend one count slot. An underestimated cost does not bound actual job memory or CPU. A queue budget is not an allocator or process-wide memory bound. Each instance has its own budget.

```rust
use fang_workers::{Queue, Refusal};

let mut queue = Queue::new(2, 10).unwrap();
assert!(queue.try_push(String::from("report"), 8).is_ok());

let refused = queue.try_push(String::from("summary"), 4).unwrap_err();
assert_eq!(refused.reason, Refusal::CostLimit);
// Decide locally whether to discard, report overload or submit elsewhere.
assert_eq!(refused.job.as_str(), "summary");

queue.close();
let item = queue.pop().unwrap();
assert_eq!(item.job.as_str(), "report");
assert_eq!(item.cost, 8);
assert!(queue.pop().is_none());
```

Construction reserves ring space for the configured count using the pinned standard library. The count and cost checks precede insertion. Available memory and allocator behavior remain assumptions; allocation exhaustion is not a recoverable queue refusal and this package does not promise a physical memory or wall-clock bound.

## Ownership and closing

The API takes exclusive mutable access to the queue. The queue does not acquire an application queue lock, start a thread or asynchronous task, schedule a wait, read a clock, invoke a job callback or run a job handler. The caller owns any synchronization and must not invoke application work while holding its queue lock. The standard library and allocator retain their own behavior.

A successful `pop()` transfers the oldest job and its exact original cost to the caller, releasing only the queued charge. Running work is not charged to this queue, even if a popped job has not yet finished. A coordinator can use the separate running budget below to retain the declared job charge; it still owns all physical worker limits. Releasing queued cost is not cancellation, completion or a promise to execute the job.

`close()` permanently refuses new jobs without discarding existing ones. Repeated closing does nothing. The caller may continue popping all accepted jobs in FIFO order. Dropping the queue drops its remaining owned values according to normal language ownership, including any caller-defined destructors; it does not dispatch job handlers. The package does not reclaim forgotten owners or force cancellation.

`Queue::snapshot()` contains the queued depth, declared queued cost, configured caps, closed state and saturating refusal count. No job content, names or payloads are exported. The queue snapshot remains independent of running work.

## Separate running accounting

`RunningBudget::new(max_jobs, max_cost)` chooses a separate cap of 1–1,024 running charges and a caller-defined cost budget. A zero-cost job still spends one running slot. `try_reserve(cost)` returns a `RunningPermit` or `Refusal::Closed`, `Full` or `CostLimit` in that order. The caller retains all job ownership on a standalone reservation refusal. No job is executed or allocated by this helper.

Use `Queue::try_start(&running)` when moving a queued job into running accounting. It first reserves the oldest job's original cost in the running ledger and only then pops it, releasing its queued charge. An empty queue returns `Ok(None)` without attempting a running admission. If the running ledger refuses, the queue, selected job and queued charge are unchanged; only the running refusal counter increases. The FIFO does not bypass a costly head job. Choose compatible queue and running cost units and consider whether a queued job can ever fit the running cap. An application can still use the original `pop()` explicitly to take ownership of an unstartable job. Closing the queue still allows accepted jobs to drain.

```rust
use fang_workers::{Queue, Refusal, RunningBudget};

let running = RunningBudget::new(1, 8).unwrap();
let mut queue = Queue::new(2, 10).unwrap();
assert!(queue.try_push(String::from("report"), 8).is_ok());
assert!(queue.try_push(String::from("summary"), 2).is_ok());

let (item, permit) = queue.try_start(&running).unwrap().unwrap();
assert_eq!(item.job.as_str(), "report");
assert_eq!(permit.cost(), item.cost);
assert_eq!(queue.snapshot().queued_cost, 2);
assert_eq!(running.snapshot().running_cost, 8);
assert!(matches!(queue.try_start(&running), Err(Refusal::Full)));

// The local work has ended. The owner returns this running charge.
permit.finish();
let (item, permit) = queue.try_start(&running).unwrap().unwrap();
assert_eq!(item.job.as_str(), "summary");
drop(permit);
assert!(queue.try_start(&running).unwrap().is_none());
assert_eq!(running.snapshot().running_jobs, 0);
```

A permit borrows its specific ledger and is neither copyable nor cloneable. Its drop, including ordinary scope exit, releases exactly one count slot and its declared cost from that ledger. `finish()` consumes it with the same effect. The local coordinator must keep the permit until the corresponding physical work actually terminates, not merely until a cancellation request, deadline or disconnected client is observed. Forgetting a permit retains its charge for the remaining lifetime of that ledger; no other permit can release it. Do not discard the ledger while physical work remains outstanding. The helper does not enforce a job lifecycle or cancellation protocol.

`RunningBudget` uses local scalar cells and is not `Sync`; it is intended for use on one coordinator thread, with multiple outstanding permits kept by that owner. It does not create threads or locks. If a separate worker runs a job, the coordinator must keep the charge until it learns that the worker has finished. The application owns that synchronization and any work identities. A running ledger's `close()` refuses new reservations but does not release active ones. `RunningSnapshot` reports running count and declared cost, caps, closed state and saturating refusal count. Neither ledger measures physical memory, time or execution; no job content is exported.

## Verification and next steps

The independent module uses the pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1 and only the standard library. The [package workflow](../../.github/workflows/fang-workers.yml) builds `//:fang_workers` and runs `//:queue_test` in this standalone root on the project's hosted Linux runner, with the pinned toolchain and proofs enabled. Native test fallback is disabled; the ordinary test output reports the discovered finite tests. The new running slice requires a successful exact hosted result; the initial queue result does not verify it.

Production queue and running admission and removal reuse the [three scalar contracts](src/math.rt) for count room, checked cost reservation and checked cost release. They state the numeric decisions without requiring machine-width wraparound or unchecked arithmetic. The private bookkeeping relies on stored jobs and issued permits each contributing their declared cost; an inconsistent release is an internal invariant failure, not a public overload result. The finite [tests](src/tests.rt) retain invalid count, zero and maximal cost, overflow refusal, ownership on refusal, FIFO, returned charges, repeated full-count reuse, closing and drain, and add running saturation, refusal without queue mutation, independent ledger release, closing and forgotten permits. Neither whole mutable accounting invariant is a machine-checked contract here. Exact hosted proof/native checks for the new slice and separate reviewed negative/equivalent/restored arithmetic evidence are still required.

A complete executor still needs bounded physical workers, integration of these local running charges with a synchronization and cooperative cancellation policy, timeouts, worker startup failure, shutdown/drain/error and final publication guarantees, real concurrency and consumer tests, and an application-owned Fang CompletionSender example without a generic HTTP dependency. The #669 comparison with the downstream application queue at 1, 4 and 16 concurrent clients, including saturation, remains an independent future benchmark. This package makes no performance, fairness, liveness or exactly-once claim.
