# Bounded metric reducer (source candidate)

`fang_metrics` is an independent optional pure counter and duration-histogram
reducer for [#213](https://github.com/hvckfy/Rattle-Fang/issues/213). It depends
only on the pinned Rattle standard library and does not link into the default
Fang runtime. This first slice accepts observations from its caller; it does not
measure time, install request hooks, interpret a transport event, export
Prometheus text or open a listener. Hosted qualification is pending.

## Register a finite series table

A `SeriesKey` combines a caller-defined numeric route ID (0–63), a finite
`Method` enum and an exact status code in 100–599. The enum has Get, Head, Post,
Put, Patch, Delete, Options, Connect, Trace and Other labels. These labels
describe caller-supplied observations; they do not enable HTTP methods.
`Reducer::new` accepts up to 64 distinct keys, including an empty table, and
preserves the caller's order. Invalid route IDs/status codes, duplicate keys,
and over-limit registration are refused. Observing an unregistered key
returns a static refusal and does not create a series.

The application must assign stable route IDs from its **finite configured
route-pattern inventory**, not derive labels from a request's raw path,
headers or identity. No text label, path, raw request value is
accepted by this reducer, and no dynamic lookup/registration policy is
provided. A future adapter can translate the fixed numerical IDs to its
known route patterns; the reducer itself has no route matcher.

The proposed public API can be used as follows (native consumer verification
pending):

```rust
use fang_metrics::{Method, Reducer, SeriesKey};

let read = SeriesKey::new(0, Method::Get, 200)?;
let mut metrics = Reducer::new(&[read])?;
metrics.observe(read, 5_000)?; // caller supplies integer microseconds
let value = metrics.get(read).unwrap().snapshot()?;
assert_eq!(value.count(), 1);
assert_eq!(value.sum_us(), 5_000);
assert_eq!(value.finite_counts()[0], 1);
assert_eq!(metrics.status_class_count(2)?, 1);
```

## Exact bounded arithmetic

Each accepted observation advances the selected series count, its integer
microsecond sum and one disjoint duration bin. The 11 inclusive finite
upper boundaries, in microseconds, are:

`5000, 10000, 25000, 50000, 100000, 250000, 500000, 1000000, 2500000, 5000000, 10000000`.

The last disjoint bin contains all durations above the last finite boundary
(including `u64::MAX` if representable in the sum). Zero is allowed.
A snapshot exposes cumulative finite counts in that order, total count
and sum, and a positive-infinity count equal to total count. A read-only
status-class count sums the exact status series across all registered
methods and routes, for classes 1–5. It is not a second counter updated at
observation time.

The count, sum and selected-bin additions are checked before any field is
changed. If one addition overflows, the observation is refused with no
partial mutation or saturation. The cumulative snapshot checks addition
and the internal total; status-class aggregation also refuses overflow
rather than wrapping. There is no implicit reset, eviction, loss
compensation or clock conversion.

The table contains at most 64 series with 12 disjoint 64-bit bins, one
count and one sum each. Construction performs bounded duplicate checks
and allocates the table; observing one key uses at most 64 comparisons
and 11 finite-bound comparisons and does not allocate or register a key.
Snapshots are read-only and use fixed storage. These are logical bounds,
not measured memory usage, throughput or latency. The reducer is
single-owner: callers need their own synchronization and a separate
decision about exactly when a completed request is observed.

## Independent finite evidence and proof scope

The package pins Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`
and Bazel 9.3.1, the existing independent-package baseline. It has no
additional dependency, foreign import or service. The native test and
independent consumer targets disable fallback.
The [production-called scalar contracts](src/math.rt) specify admission
bounds, exact status-class division, inclusive comparison and the
mathematical checked-addition boundary; the latter follows the existing
ordinary [checked deadline pattern](../fang-resilience/src/math.rt).
They are proof-native source obligations, not a claim that the current
candidate compiled or the complete mutable table/histogram has a proof.

The [native fixture](src/tests.rt) covers empty and maximal registration,
duplicate and unknown series, all finite upper boundaries and adjacent
values, zero, maximum unsigned duration, count/sum/class
overflow, unchanged state on refusal, and internal total consistency.
The [separate ordinary consumer](tests/consumer.rt) checks the twelve
synthetic observations and four exact series from the [Atuin reference profile](https://github.com/hvckfy/Fang-Atuin/blob/5b1273fe40df730d86e62543c8ffc51e3758cfd3/fixtures/http-metrics-profile/profile.json)
using literal cumulative counts and sums, replacing the fictional path
labels with fixed numeric route IDs. It exercises only the reducer's
public API. The reference profile is an arithmetic fixture, not an
actual stock Atuin recorder exposition or measured HTTP latency.

The [independent targets](BUILD.bazel) name `//:fang_metrics`,
`//:metrics_test` and `//:metrics_consumer` (the latter two disable
fallback). They are intended for normal pinned GitHub-hosted Linux
qualification. The proposed [package workflow](../../.github/workflows/fang-metrics.yml)
uses the existing ordinary read-only independent-package pattern to build
these exact targets, run the native tests and run the independent consumer.
No native build, proof verdict, unit execution or consumer result is claimed
yet. Do not infer a pass from unrelated core checks.

## Remaining integration

[#213](https://github.com/hvckfy/Rattle-Fang/issues/213) remains open.
The default runtime, actual server/connection and worker counters,
measurement boundary, concurrency, disable/on-off cost, bounded
exposition and application integration remain separate. Prometheus /
OpenMetrics output is [#382](https://github.com/hvckfy/Rattle-Fang/issues/382);
structured request logging and nonblocking delivery are
[#83](https://github.com/hvckfy/Rattle-Fang/issues/83) and
[#138](https://github.com/hvckfy/Rattle-Fang/issues/138). No actual
request, socket-delivery, recorder/exporter, deployment compatibility,
service parity or performance claim follows from these synthetic values.
