# Fang vs. Gin benchmarks

The [Fang benchmarks workflow](../.github/workflows/benchmarks.yml) compares two HTTP server stacks on a single GitHub-hosted Linux runner. It measures the complete loopback exchange, not routing in isolation or performance on a production network.

## Latest verified results

**NO VERIFIED RUN.** The tested Fang revision, runner results, and relative deltas are **NOT YET RECORDED**. The [workflow run history](https://github.com/hvckfy/Rattle-Fang/actions/workflows/benchmarks.yml) is the source for hosted attempts once the workflow is available. An attempt is not a verified result unless build, request-generator tests, correctness checks, and artifact publication pass.

| Matrix | Payloads | Connection modes | Concurrent clients | Latest verified results |
| --- | --- | --- | --- | --- |
| Routine | Plaintext, static JSON | HTTP/1.1 keep-alive and new TCP | 1, 16 | NOT YET RECORDED |
| Extended (manual) | Both | Both, including the routine cases | 1, 16, 64, 256, 1024 | NOT YET RECORDED |
| JSON object serialization | Excluded (no equivalent serializer) | Not applicable | Not applicable | NOT YET RECORDED |

For a verified snapshot, link the exact workflow run and attempt, state its Fang commit and tool versions, and report repeated values and relative deltas from its artifacts. Do not turn provisional or failed attempts into a comparison.

## Workload

- Both [Fang](../benchmarks/fang_server.rt) and [Gin](../benchmarks/gin/main.go) register the two endpoints below with no middleware or access logging. Each request is bodyless HTTP/1.1 and expects `200`, without compression or TLS.
- Both bind an OS-assigned port on `127.0.0.1`. Both use five-second idle/read/write timeout settings, but their timeout accounting, framing, kernel socket options, and admission are not identical. Fang uses the public `App` to compile the router, plus `Server::run_concurrent` with 64 workers, a queue of 1024 accepted connections and a 100-request keep-alive cap. This is **not** the serial README example. Gin uses `gin.New` in release mode with Go `net/http` connection scheduling, not a 64-worker emulation. At more than 64 clients, Fang can queue connections while workers remain tied to active sockets.
- The [request generator](../benchmarks/client/main.go) runs a fixed number of sequential clients with one socket each and no pipelining, retries, or redirects. New-TCP opens one connection per request and sends `Connection: close`. Keep-alive sends up to 16 sequential requests on each socket and sends `Connection: close` on the last one. Smaller final batches are allowed: at 1024 clients the measured batch is four requests. Both frameworks get the same request sequence and reconnect pattern for a given case.
- Each sample starts a fresh process, waits for its bound port, checks one readiness request, then warms up with at least 1024 total requests and four per client. The measured phase uses 4096 requests split equally among the clients. The harness verifies the HTTP version, status, content type, length, body, expected connection policy, and request/connection counts. Closing the control pipe requests clean shutdown; a timeout or nonzero exit fails the sample.
- Builds and client tests finish before sampling. The [runner script](../benchmarks/run.py) runs the servers sequentially with the same inherited CPU affinity and orders each case Fang, Gin, Gin, Fang. Server and load generator share the runner. CPU quota, hardware, neighboring workload, and process history can vary across workflow runs. The benchmark has no performance threshold.

| Endpoint | Content-Type | Exact body (no trailing newline) |
| --- | --- | --- |
| `GET /plaintext` | `text/plain; charset=utf-8` | `Hello, World!` |
| `GET /json` | `application/json` | `{"message":"Hello, World!"}` |

JSON measures delivery of fixed bytes, not object serialization or binding. Fang validates the owned JSON response bytes on each request; Gin returns the matching pre-encoded bytes with `Context.Data`. The response bytes match, but the implementations do not incur identical validation or allocation work. This is not a comparison of `Context.JSON` against a Fang object encoder.

## Toolchain and provenance

These are configured inputs, not evidence that a benchmark ran.

| Input | Pin or provenance |
| --- | --- |
| Runner | GitHub-hosted `ubuntu-24.04`, Linux x86-64. The report records the runner image version, kernel, CPU model and affinity. |
| Fang and benchmark tools | Exact pull request head or selected event commit. The client and Python supervisor source are in that checkout; the runner's Python version is recorded. |
| Rattle | [`3237c1496bb7566637d2bacf51c67d8c984d4e56`](https://github.com/anthropics/rattle/commit/3237c1496bb7566637d2bacf51c67d8c984d4e56). The pinned [prebuilt installer](https://github.com/CS21B043/setup-rattle/blob/904e1c6fca6a3562a1964d2b281451dd12ba0316/action.yml) verifies the archive on installation, the compiler checksum, and the upstream source commit. No source bootstrap. |
| Bazel and optimization | [`9.3.1`](../benchmarks/.bazelversion); the [benchmark target](../benchmarks/BUILD.bazel) sets `o3 = True` per the [pinned Rattle guide](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md#setting-up-a-crate). Proofs stay enabled. |
| Go | [`1.26.12`](https://go.dev/dl/), installed by the pinned action and verified from [`go.mod`](../benchmarks/gin/go.mod). Gin and the client use normal optimized `go build -trimpath`, without cgo. |
| Gin | [`v1.12.0` at `73726dc606796a025971fe451f0aa6f1b9b847f6`](https://github.com/gin-gonic/gin/commit/73726dc606796a025971fe451f0aa6f1b9b847f6). Its [MIT-licensed source](https://github.com/gin-gonic/gin/blob/73726dc606796a025971fe451f0aa6f1b9b847f6/LICENSE) and transitive modules are benchmark-only. The [module checksums](../benchmarks/gin/go.sum) pin downloads, and the artifact records the modules linked into the executable. |

Gin is the requested comparison target and adds no dependency to Fang itself. The load generator and runner use only their language standard libraries.

## Metrics and artifacts

`results.json` contains the exact revisions, runner metadata, execution order, per-sample metrics, and complete comparison rows. The artifact also includes build output, server stdout/stderr, and raw readiness, warm-up, and measurement records, including individual successful request latencies. The job summary presents each sample and per-framework medians for the successful matrix. A failed or incomplete matrix does not have a comparative step summary.

- **Throughput and latency:** successful requests per measured wall-clock second; each request is timed through body validation, including a TCP dial when it creates a connection. Average and nearest-rank P50/P95/P99 are calculated over successful requests within each valid sample. The comparison reports throughput and P99 medians across the samples; delta is `(Fang / Gin - 1) × 100%`, so positive means higher throughput or higher latency, respectively.
- **Requests:** success and error counts exclude readiness and warm-up. A client stops after its first error; the report distinguishes failed and unattempted requests.
- **Server CPU and peak RSS:** CPU is the server process user+system tick delta during the load-generator process window (`100%` is one logical CPU). It excludes the client and may exceed `100%`; sub-tick deltas are unavailable. Peak RSS is Linux `VmHWM` from server startup through the end of measurement, including warm-up. It is not a measurement of client or total machine memory.
- **Executable size:** file size in bytes as built, without extra stripping; it reflects compiler, runtime, dependencies, and file-format differences.
- **Missing metrics:** JSON `null` with a status or reason, not a measured zero. Short samples are particularly sensitive to scheduler timing and CPU tick resolution.

## Reproduce on hosted Linux

The workflow runs the routine matrix on benchmark-affecting PRs and `master` pushes using [GitHub path filters](https://docs.github.com/en/actions/writing-workflows/workflow-syntax-for-github-actions#onpushpull_requestpull_request_targetpathspaths-ignore); routine docs-only changes do not trigger it. Do not require this path-filtered workflow as an unconditional branch check. To rerun both modes at all five client counts on an authorized branch with the workflow available, dispatch:

```sh
gh workflow run benchmarks.yml --repo hvckfy/Rattle-Fang --ref master -f matrix=extended
```

Use `matrix=routine` for the two routine client counts. Open the specified attempt in the [run history](https://github.com/hvckfy/Rattle-Fang/actions/workflows/benchmarks.yml), read its summary, and download `fang-benchmarks-<attempt>` to inspect the raw logs and `results.json`. Artifacts are retained for 30 days. When checking a result, confirm `status: passed`, the exact Fang revision and intended matrix before updating the snapshot.
