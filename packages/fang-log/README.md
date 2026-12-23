# Fang queued structured logging (optional)

This independent module depends on the compiled-router opt-in request-log hook in Fang. It is not a dependency of ordinary Fang. It observes the same provisional dispatch status, draft and time, not transmitted bytes, network completion or stream/WebSocket/deferred lifecycle. Only registered method and mounted pattern or fixed route categories are retained; no input URL, query, header, credentials, body, or raw method on a miss.

```rt
use fang::App;
use fang_log::{QueuedLog, json_line};
use std::io::Write;

// Open a caller-selected writer before serving (example uses a file).
let mut file = std::fs::File::create("access.jsonl")?;
let log = QueuedLog::start(1024, 64, move |records| {
    for record in records { file.write_all(&json_line(record))?; }
    Ok(())
})?;
let producer = log.producer();
let mut app = App::new();
app.set_request_log_sink(move |event| producer.submit(event));
// Register routes, build the router, serve and stop it first.
// Then call log.shutdown(Duration::from_secs(2)) and inspect log.counts().
```

A caller owns and chooses the writer; no output destination, retry, timestamp, identity or telemetry transport is implicit.

Bounds and lifecycle:

- Queue 1..=4096 records. The worker swaps with a preallocated spare buffer, then writes slices of 1..=configured batch limit (no larger than the queue). At most two queue-sized record buffers are retained, plus one fixed record on each in-flight producer's stack; the writer's own allocation/resources are its responsibility. One detached worker per adapter, never restarted. Setup uses the pinned standard allocator and thread spawn; process-level resource exhaustion may abort rather than return a recoverable error. Producer clones keep shared state alive.
- Each record has fixed 32-byte method and 256-byte pattern storage. Longer registered labels are rejected and counted; no ambiguous truncation. JSON Lines uses printable ASCII literals and `\\u00XX` for all other bytes including quote and backslash. This is a reversible byte encoding, not Unicode interpretation of multi-byte UTF-8. Sentinel method/pattern are null. Missing status/time are null. JSON formatting occurs only where the caller invokes the formatter, normally the worker.
- A producer uses one atomic admission attempt; contention, full queue, oversize and closed admission are separate drop counters. The private queue mutex is acquired only after the gate succeeds, and the guard is dropped before releasing the gate. There is no competing locker under this invariant. It never waits for the writer, retries, performs I/O or grows the preallocated queue. The worker releases the gate before calling the writer. Thread scheduling and the runtime are not real-time guarantees. A caller callback must not panic (the pinned runtime may terminate on panic).
- A successful writer result counts the batch as written; this is a callback acknowledgment, not a durability guarantee. The drain budget covers admitted records, not a separate buffered writer flush: if your destination requires flushing, include it in the writer callback. A writer error stops admission and attempts no retry; the entire attempted batch is counted as uncertain (a partial write is possible), and remaining accepted records not passed to the writer are discarded. No retry duplicates. Counters are independent snapshots; increments use a single atomic add and sticky saturation once overflow is observed. At the theoretical u64 wrap boundary a concurrent snapshot can temporarily see a wrapped value before saturation is published. Normal-range quiescent counts are exact.
- Shutdown closes admission and polls for completion within a monotonic caller budget (subject to scheduler/clock resolution). On timeout or clock failure it requests abandonment of records not yet handed to the writer. An arbitrary writer callback cannot be interrupted. Timed-out work may retain one bounded worker/state until the callback returns; avoid creating unbounded replacements and ensure your writer has its own I/O deadline. Dropping the owner requests abandonment without joining. A worker does not claim delivery for discarded or uncertain records. At quiescence accepted = written + uncertain + discarded unless saturated; every attempted submission is accepted or one admission drop.
- No asynchronous request processing or transport changes. If you do not enable this adapter, no worker, buffer, formatter or queue work is created. The adapter is independent of metrics and distributed tracing.

Build inside this package with the repository's pinned proof-enabled Rattle workspace and Bazel version. The checkout uses a local Fang module override; a downstream app must declare the Fang and Rattle pins itself, with a Fang revision that contains the request-log hook. No additional runtime dependencies or foreign code.

The hosted comparison uses one proof-enabled O3 fixture, the canonical request generator, and rotating disabled/inline/queued arms on the same runner. Both enabled arms serialize the same JSON record and write per record to `/dev/null`; this isolates scheduling and formatting rather than storage durability. The inline arm holds a writer mutex on the serving path; the queued arm uses capacity 1024, batch 64. Plaintext and JSON, keep-alive and new-TCP, 16/64/256 clients, six repetitions, 16384 timed requests per sample. Active RPS, p99, CPU (process during client window, including queue worker but excluding subsequent shutdown flush), peak RSS and exact record disposition are retained; dropped records are not throughput successes. Synthetic blocked/failing writer and admission tests are separate from the benchmark. Hosted evidence is pending in #138; no performance guarantee or full lifecycle proof is implied.
