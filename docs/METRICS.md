# Bounded request and listener metrics

Metrics are optional and off by default. Call `App::enable_metrics()` or
`RouterBuilder::enable_metrics()` during setup; both return a cloneable
read-only `MetricsHandle`. Repeated calls on one builder return the same
handle. `snapshot()` returns None before successful build or when that
builder fails. A mounted module's handle is not used by the final router:
enable metrics on the final App/RouterBuilder. The snapshot can outlive
the router. It allocates a copy on the caller's thread and is not an
atomically coherent read across fields.

Metrics add no dependency, exporter, server-side queue, or standard
`ServerConfig` literal field. When both request logging and metrics are
disabled, the dispatch path has no additional clock, counter, pattern
retention, allocation or I/O for observation. Listener paths check an
optional metrics reference before counter updates; disabled overhead is
measured independently. When both are enabled, route selection and
dispatch timing and retained patterns are shared, with metrics recorded before the inline log
sink. The metrics-only path does not invoke a log sink.

## Request measurements

The compiled route inventory is fixed at build, with at most 256
registered routes, method labels at most 64 bytes and fully mounted
patterns at most 1024 bytes each. A configuration exceeding these
bounds rejects the build only when metrics are enabled. The registered
method and pattern are retained exactly, plus four fixed categories:
not found, method not allowed, CORS preflight and invalid upgrade. No
client-controlled method on a miss, URL, path captures, query strings,
credential/header values or request body become labels. Application
authors should also avoid embedding secrets in configured labels.

Each dispatch contributes to one row and one provisional response
status class (unknown, 1xx, 2xx, 3xx, 4xx or 5xx). Duration is monotonic
time from the optional observation lookup through completion of the
compiled router's dispatch, before metrics recording and the log sink.
It excludes preceding connection/queue/head parsing, later response
serialization and wire transfer; body reads that occur inside a
reading handler are part of dispatch. Parser rejects before dispatch
are not counted. A missing clock result counts the status but not a
duration observation. Stream/upgrade/deferred draft times are the
initial dispatch only, not the later callback or connection lifecycle.

`METRIC_DURATION_BOUNDS_NS` gives inclusive finite bounds 100µs, 1ms,
5ms, 10ms, 50ms, 100ms, 500ms, 1s; the ninth bucket is +Inf. The native
buckets are disjoint (one bucket per valid clock observation). Sum is
nanoseconds. Exporters can compute cumulative bucket counts and total
observed duration count from these disjoint counters, with saturating
addition. Missing clock count is separate. All cumulative counters use
one atomic add and permanent saturation once overflow has been
observed; a concurrent snapshot at the theoretical u64 wrap boundary
can briefly see a wrapped value before saturation is published. In
normal range, at quiescence counts are exact. No snapshot transaction,
ordering guarantee across fields, or proof of arbitrary observer
liveness is implied.

## Listener measurements

For the ordinary compiled HTTP/1 Server serial, fixed concurrent and
adaptive entry points, the same router's handle aggregates:

- active admitted connection slots (parked, claimed, upgraded or
  deferred slots; answered kernel-tail linger is excluded). Serial
  entry counts the active exchange including synchronous close;
- busy workers holding a successful connection lease, which includes
  its processing and cleanup, not idle watchers/resting workers.
  A serial active exchange counts as one. Neither gauge measures CPU
  utilization or all open descriptors;
- accepted sockets refused because the concurrent slot budget is full
  (no HTTP response implied). Unaccepted kernel backlog, stop-race
  closes and all other failures are not this counter;
- actual accept attempts taking descriptor shortage (EMFILE/ENFILE)
  and memory shortage (ENOBUFS/ENOMEM) backoff branches, not dropped
  requests or the number of exhausted descriptors.

At normal quiescent listener shutdown the connection and worker gauges
return to zero. This scope does not promise metrics parity across
the optional TLS or HTTP/2 server, exact-route/legacy entry points,
or final stream/WebSocket/deferred transport results.

## Protected Prometheus text example

See the [independent consumer](../tests/consumer/metrics_example.rt),
which registers a loopback-only `/metrics` route and uses a handle
captured before router build. It formats current snapshot data outside
the hot counters, outputs the Prometheus text format, converts
disjoint buckets to cumulative counts, percent-encodes non-ASCII and
special registered label bytes, and includes the missing-clock count.
The sample's histogram uses integer nanoseconds explicitly. The
scrape itself becomes a dispatch observation only after its draft is
returned. This small example is not a general exporter (#382); a very
large configured route table may require a separate larger response
budget or streaming exposition.

Do not expose diagnostic endpoints publicly: mount on a protected
administrative listener or add appropriate access controls. The
example binds only to loopback; it does not implement authentication.
The same shared router may be served on several listeners, but
listener counters aggregate rather than label by client/address.

## Evidence

The native tests target fixed bucket boundaries, status classes,
missing clocks and counter saturation; setup bounds and handle
installation; admission/refusal, expiry/close/linger, worker leases,
serial/adaptive serving and injected actual shortage branches. The
consumer exercises concurrent matched/early/error/miss/preflight and
invalid upgrade dispatch, redacted label integrity, simultaneous inline
logging and the real metrics route. The separate
[overhead workflow](../.github/workflows/metrics-diagnostic.yml) uses
one proof-enabled O3 benchmark binary with disabled/enabled arms; it
retains matched performance and resource results and a quiescent
request/gauge witness. Exact hosted results are required before merge.
These are scoped tests and proof-enabled builds, not a full formal
metrics or kernel lifecycle theorem.
