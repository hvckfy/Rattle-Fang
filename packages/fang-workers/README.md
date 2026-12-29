# Fang workers: bounded job queue (experimental)

The first standalone, optional [application executor slice (#669)](https://github.com/hvckfy/Rattle-Fang/issues/669) is an owned FIFO for application jobs. It does not depend on Fang core, HTTP, TLS, a process interface, a scheduler, job-specific policy or a new foreign library. Nothing is enabled in the ordinary framework. The queue is a source candidate; exact hosted verification is required.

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

A successful `pop()` transfers the oldest job and its exact original cost to the caller, releasing only the queued charge. Running work is not charged to this queue, even if a popped job has not yet finished. An application executor must maintain separate physical worker and running-cost budgets until work actually terminates. Releasing queued cost is not cancellation, completion or a promise to execute the job.

`close()` permanently refuses new jobs without discarding existing ones. Repeated closing does nothing. The caller may continue popping all accepted jobs in FIFO order. Dropping the queue drops its remaining owned values according to normal language ownership, including any caller-defined destructors; it does not dispatch job handlers. The package does not reclaim forgotten owners or force cancellation.

`snapshot()` contains the queued depth, declared queued cost, configured caps, closed state and saturating refusal count. No job content, names or payloads are exported. There are no in-flight, queue-wait or execution-time counters in this slice.

## Verification and next steps

The independent module uses the pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1 and only the standard library. The [package workflow](../../.github/workflows/fang-workers.yml) builds `//:fang_workers` and runs `//:queue_test` in this standalone root on the project's hosted Linux runner, with the pinned toolchain and proofs enabled. Native test fallback is disabled; the ordinary test output reports the discovered finite tests. This source candidate still requires a successful exact hosted result.

Production admission and removal call the [three scalar contracts](src/math.rt) for count room, checked cost reservation and checked cost release. They state the numeric decisions without requiring machine-width wraparound or unchecked arithmetic. The private queue bookkeeping relies on each stored item's exact declared cost contributing to the queued total; an inconsistent release is an internal invariant failure, not a public overload result. The finite [queue tests](src/tests.rt) cover invalid count, zero and maximal cost, overflow refusal, ownership on refusal, FIFO, returned charges, repeated full-count reuse, closing and drain. The whole mutable queue invariant is not a machine-checked contract here. Exact hosted proof/native checks and separate reviewed negative/equivalent/restored arithmetic evidence are still required; no proof or test is claimed passed.

A complete executor still needs bounded physical workers and in-flight accounting, a synchronization and cooperative cancellation policy, timeouts, worker startup failure, shutdown/drain/error and final publication guarantees, real concurrency and consumer tests, and an application-owned Fang CompletionSender example without a generic HTTP dependency. The #669 comparison with the downstream application queue at 1, 4 and 16 concurrent clients, including saturation, remains an independent future benchmark. This package makes no performance, fairness, liveness or exactly-once claim.
