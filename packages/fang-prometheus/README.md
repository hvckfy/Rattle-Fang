# fang-prometheus

An optional exporter for Fang's HTTP/1 dispatch and listener metrics. Importing Fang alone creates no listener, enables no counters, and does not link this package. The package has no Prometheus client SDK or server dependency; validation in CI uses the upstream server and `promtool`.

## Serving metrics

Call `enable_metrics()` on the **data** app before compiling its router. Keep the returned handle and build an `Exporter` for a **separate admin** app. Bind that app explicitly to loopback or a private interface; do not attach it to the public service by default. Supply an authorization predicate appropriate for the deployment. The package does not choose credentials or provide TLS. A bearer token without TLS is unsuitable on an untrusted network.

```rust
let handle = data.enable_metrics();
let text = Exporter::new(
    handle,
    ScrapeConfig {
        max_bytes: 256 * 1024,
        min_interval: Duration::from_secs(1),
    },
    authorize_admin_request,
)?;
admin.get(b"/metrics", move |r, _| text.respond(r, Format::PrometheusText))?;
```

This excerpt assumes the caller owns the two apps and the authorization function. See [the executable fixture](tests/fixture.rt) for a standalone loopback example. Its fixed credential is for disposable tests only. Set the admin server's response-body limit to cover the configured exposition cap; set finite read/write timeouts and bound its workers and connection queue independently. Caller code chooses a fixed format per endpoint: `Format::PrometheusText` serves Prometheus text 0.0.4; `Format::OpenMetricsText` serves OpenMetrics text 1.0, including the final EOF marker. There is no implicit Accept negotiation.

## What is measured

- `fang_dispatch_requests_total` counts router response **drafts** by configured route and status class, not successful delivery of a response body.
- `fang_dispatch_duration_seconds` is a histogram of measured router-dispatch intervals. It does not include accepted-socket waiting, network delivery, or time spent streaming. Missing monotonic-clock samples increment `fang_dispatch_missing_clock_total` instead. The last cumulative bucket and the sample count are computed from the same bucket capture.
- Active connections and busy workers are current HTTP/1 server gauges. Refused connections, descriptor shortages and memory shortages are cumulative server events. This is not a counter of every socket rejected in the kernel.
- The labels `kind`, `method`, and `pattern` come from configured routes or fixed nonmatch categories. Captured path components, queries, peer addresses and headers are not labels. Route names themselves are public to a permitted scraper: do not put secrets in configured patterns.
- Each response is rendered from one bounded snapshot. Its independently sampled counters and gauges are not a system-wide atomic snapshot. A concurrent dispatch can be reflected in some series before others. Resets on restart and counter saturation are possible.

## Limits and failure behavior

An exposition is either complete or rejected. The output cap must be between 1 byte and 1 MiB. A route count, label or duplicate-route violation in a caller-supplied snapshot makes `render` return `InvalidSnapshot`. Output too large returns `TooLarge`. The bound applies to encoded body length, not total process RSS. Quotation, backslash and line feed are escaped in text-label form. Other non-printable/non-ASCII bytes and literal percent are represented as uppercase `%HH` sequences, so different raw labels are not conflated.

For an endpoint, failed authorization returns 403. A busy exporter or a new scrape within the configured interval returns 429 without waiting on the scrape lock. An unavailable snapshot, unavailable clock or output that cannot fit returns 503 without leaking a partial exposition. The lock covers the bounded snapshot/render, not subsequent writes to a network client. Its interval applies per exporter instance, not globally across multiple listeners or processes; application request handlers do not acquire this lock. The supplied authorization predicate is caller code and must itself be bounded.

## Verification

Native renderer tests cover escaping, counter metadata and EOF, bucket consistency, output boundaries, authorization and contention. The hosted integration starts separate data/admin listeners, exercises caps and concurrent scrapes, passes the Prometheus text through `promtool`, and makes a real Prometheus server scrape and query both formats. The optional performance workflow compares disabled, enabled without scrapes, and enabled with a synthetic 20 Hz scraper on the same hosted runner. Its results describe those workloads, not a universal overhead bound.
