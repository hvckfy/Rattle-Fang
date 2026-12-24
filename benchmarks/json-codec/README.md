# JSON codec HTTP/1 profile

This is a dedicated hosted diagnostic for [#484](https://github.com/hvckfy/Rattle-Fang/issues/484). It neither changes the ordinary benchmark workload nor adds a runtime dependency. No result is claimed until the exact hosted run and raw artifacts have been reviewed.

## Scope and reproducibility

The [JSON codec workflow](../../.github/workflows/json-codec-profile.yml) runs only on its own files or an explicit dispatch. For a pull request it compares the exact current event base and head. For a manual run, use an unchanged candidate branch and the exact full ancestor commit:

```sh
gh workflow run json-codec-profile.yml --repo hvckfy/Rattle-Fang --ref <candidate-branch> -f reference=<full-base-sha>
```

Record the resulting run/attempt and actual candidate SHA. A stale base or head is not a merge gate. The source pair must have identical existing Go client and Python benchmark tooling. The workflow compiles the *identical* `default.rt` independent consumer against both commits in the same workspace and with the same pinned Rattle/Bazel and `o3 = True`. The two default images and the candidate-only `large.rt` image each have a native proof verdict. The actual analyzed verdict command must use checked logic and no axioms; a missing ledger alone is not proof evidence.

The shared Go generator is not changed. A diagnostic-only copy extends its existing connection lifecycle, validation and timing with a bounded POST body and expected response file. All anchors must match the checked-in source exactly, and the original generator tests and POST positive/incorrect-body controls run on the generated copy before measuring. The same client image serves every arm. Python's existing benchmark helpers supply readiness, process CPU counters, high-water memory and runner metadata. The valid printable and escaped request bytes are independently checked using Python's standard JSON decoder/encoder, not a new library or an oracle for malformed input policy.

## Matched default small JSON

The default fixture accepts actual JSON POST requests, reads and writes JSON, and returns validated JSON. `/record` uses the ordinary indexed request tree, reads one string field, writes it through the ordinary writer, and validates the finished response. `/string` decodes one ordinary JSON string and quotes the response. Both use the old 64 KiB HTTP and JSON defaults. No new API exists in this matched fixture.

- Encoded body lengths 512 B and 8 KiB; printable or quote/backslash/C0 escape-heavy content.
- 1, 16 and 64 sequential keep-alive clients; server uses 64 workers, queue 1,024, connection cap/batch 100, both arms identical.
- Warmup 512 requests; 16,384 measured requests per small 512 B sample and 4,096 per 8 KiB sample, divided evenly across clients. Six repetitions, alternating adjacent base/head order and reversing cell order on alternate repetitions. 288 measured samples if all complete.
- Each request includes initial or periodic connection establishment when needed, actual response-body receipt and exact byte comparison. Status, media type, length, close policy, count and expected connection count are checked. No redirects, retries or pipelining.

This supplements, not replaces, the regular [latency matrix](../../docs/benchmarks.md#latency-matrix) with `benchmark-regression`, which also covers default static JSON validation and plaintext dispatch. The ordinary matrix's static payload is not object construction/request binding. Inspect paired per-cell P99/RPS/CPU/RSS variations from both runs; repeat suspected material or consistent regressions on an exact pair.

## Candidate-only large JSON

The old default codec rejects these inputs. Never report these results as superiority over base. The dedicated large fixture uses an explicit 1 MiB encoded codec ceiling in both directions, HTTP/1 request/response caps of 1 MiB, eight workers and an aggregate buffered request reservation of 8 MiB. The timed clients are 1, 2, 4 and 8, so their declared bodies fit the configured request budget. The separate `check-body-budget.py --json` fixture tests overload/recovery; the timed profile does not induce deliberate overload.

At each concurrency, run the two record/string round-trip paths with compact printable and escape-heavy canonical 1 MiB documents, and a distinct array of 8,191 zero-valued elements (plus its root index node) padded to 1 MiB with JSON whitespace. The latter validates the full index and every integer, returning a small count rather than the original bytes. Do not compare it as equivalent work to the round-trip routes. This is a bounded first large profile, not a size sweep to 8 or 64 MiB. The independent index/depth bounds stay unchanged.

Warmup 32 requests, 512 measured per sample, six repetitions, reversed cell order on alternate repetitions. 120 candidate-only measured samples if all complete. The 8 MiB request body aggregate is not an allocation quota for indexes, decoded values, writer buffers or responses.

## Retained metrics and interpretation

Each sample starts a fresh process. RPS and nearest-rank P50/P95/P99 include the same client loop and exact response validation. Server CPU per request comes from procfs user+system ticks bracketing the measured client subprocess (including its startup/output); client CPU uses the generator's process CPU measured around its worker schedule. Peak RSS is process VmHWM, including warmup; report warmed HWM and growth separately. Server and client share the observed runner affinity, not separate pinned cores. CPU resolution, CPU and build metadata, SHA-256 source/fixture/client/server identity, connection and error/unattempted counts, raw client timings, build logs, and per-sample server logs are retained in `fang-json-codec-profile-<attempt>`.

Missing/zero-resolution CPU counters, unexpected byte/connection policy, failures, timeouts, missing requests or invalid accounting fail the sample; an incomplete run is not performance evidence. A valid comparison has all six exact paired changes per cell, not a single lucky run. The profile does not prove a global memory bound, specify HTTP/2 behavior, establish 64 MiB throughput, or attribute a latency change to a particular helper without additional evidence.
