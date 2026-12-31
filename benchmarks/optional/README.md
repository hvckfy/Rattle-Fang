# Reproduce optional-package measurements

Use [Optional package measurements](../../.github/workflows/package-measurements.yml)
on a disposable GitHub-hosted Ubuntu 24.04 runner. Supply a JSON array
of distinct profile names such as `["workers","secrets"]`. Each job has
a two-hour deadline. It records the checkout, compiler and VM in
`inputs.txt`. A successful profile produces one artifact named
`measurements-<profile>-<run>-<attempt>` with a 30-day lifetime.
Check the job result and completion record before using any samples.
Failed and interrupted runs can contain partial observations.
[Run identities](runs.csv) preserve the revision, Git tree and Rattle pin.
Rows marked `debian-13` are independent local VM measurements. Numeric
run IDs identify hosted runs. Keep results from different machines separate.

| Profile | Workload | Scope |
| --- | --- | --- |
| [postgres](postgres.md) | Explicit transaction commands and managed transactions | Single active client, identical SQL, 1 or 100 connection leases |
| [mysql](mysql.md) | Manual SQL and rendered plans | Standalone adapter benchmark on MySQL and MariaDB. Use the backend fixture with `--bench`. |
| [workers](workers.md) | Local FIFO and executor | Equivalent synthetic offers with one millisecond of work, fixed 8 workers and 32 queue slots |
| [jobs](jobs.md) | SQLite leases on fresh databases | Homogeneous and mixed queues with 1, 4 and 16 workers |
| [secrets](secrets.md) | Local array and owned storage | Synthetic 96-byte buffers, a separate calibrated Rattle allocation observation |
| [allocations](../json-page/ALLOCATIONS.md) | Calibrated Rattle heap observations | Five JSON page modes with borrowed and copied controls |
| [quoted](../json-page/QUOTED.md) | Repeated and one-off canonical strings | Separate initial preparation from reuse |
| [json](json.md) | Nested writer, bounded buffer and fixed-layout writer | Output-only, independent canonical byte oracle |
| [git](git.md) | Git reads, edits and merges | Matched repositories, two object formats, cold consumer processes |
| [git-cost](git-debian.md) | Package revisions and [repository reuse](git-warm.md) | Request this profile explicitly. Runs the repository suite on both process pins, then measures a frozen consumer and three long-lived read paths. |
| [git-http](git-http.md) | ZIP, throttled ZIP and Git RPC | Loopback with direct and CGI paths, no production data |
| [files](files.md) | Memory and disk-backed staging and reads | Same native shim, warmed page cache, 100 MiB and 5 GiB |
| [resilience](resilience.md) | Policy wrapper and direct call | Healthy case with an atomic increment, one thread |
| [discovery](discovery.md) | Ready numerical endpoints | The integration profile prints four rounds at each size. Rerun the standalone target without concurrent builds for timing. |
| [transport](../../packages/fang-https-openssl/bench/README.md) | HTTP and HTTPS readiness, streams and deferred work | Same runner for base and candidate, separate fixtures |

See the [ordinary request path budget](ordinary.md) for the effect of compiling
the new streaming paths into the benchmark server.

The [pair driver](pairs.py) alternates order over six repeats for PostgreSQL,
workers and secrets. For workers, both producers retry a busy admission lock
without resetting the original offer time. The driver reports retries
separately from queue refusals. Steady clients have one outstanding job each.
Saturated clients do not wait for completion. Compare completed work and
refused work together. CPU per operation includes process setup and shutdown.
A high rejection rate changes the mix of work.

For secrets, each timed child processes one million synthetic inputs.
The [counted binary](../../packages/fang-secrets/bench/counted.rt) shares
the storage loop with the timing binary. It disables inlining and uses
the [existing debugger counters](../sync/allocations.py) on Linux x86-64.
The driver first checks the three allocator entry points on known requests.
It then counts requested bytes and calls between markers over 8 and 16
iterations. Only Rattle heap requests are observable. The timed child runs
without the debugger. No production secret is loaded.

Each profile specifies its own comparison. Shared hosted hardware introduces
noise. These observations cannot establish application parity, production
latency or a general advantage across workloads.

## HTTP components

[Paired input and admission results](http-components.md) cover header
lookup, Basic extraction, multipart, stream ownership, byte ranges
and permit contention on Debian. See the [large transfer samples](file-transfers.jsonl)
and [MCP tool samples](mcp-tools.jsonl) for the application-facing fixtures.

## Reviewed Git operations

The [Debian comparison](git-review.md) covers tag snapshots, recursive
listings, successful edits and stale preconditions in both object formats.
[Git Smart HTTP measurements](git-ready.md) compare synchronous and
readiness handlers alongside short requests and heartbeats.

## HTTP/1 transport

[Mixed HTTP/1.1 measurements](mixed-http.md) pair admission, typed downloads
and delayed completion with concurrent short requests on TCP and TLS.

See [paired HTTP and HTTPS measurements](transport.md) for ordinary requests, deferred completion, fixed lengths and binary streams. The [driver](../../.github/package-suite/transport-measure.sh) builds a separate baseline and candidate.
