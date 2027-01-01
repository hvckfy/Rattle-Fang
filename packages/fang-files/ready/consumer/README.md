# Verify private transfers and a read-only site over HTTP and HTTPS

The [listener](main.rt) and [storage backend](storage.rt) form an independent
consumer of [fang-files-ready](../README.md). It exercises [#769](https://github.com/hvckfy/Rattle-Fang/issues/769)
on loopback with explicit fixture-only admission and control routes.
Never bind these routes to a public interface.

Use the pinned Linux x86-64 runner, Bazel 9.3.1, the [OpenSSL backend](../../../fang-openssl-backend/README.md),
Python 3 and the OpenSSL command-line tool. The temporary filesystem must
support [private Linux publication](../../linux/README.md), 5 GiB sparse
files and genuine procfs. Both clients use a fresh, ephemeral certificate
and verify the loopback IP. No private key goes into results.

From this directory, with the system provider installed as in its
package instructions, build the consumer with proofs and no fallback.

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false --@fang_openssl_backend//:mode=system //:transfers
timeout 12m python3 -IB integration.py ./bazel-bin/transfers
timeout 5m python3 -IB measure.py ./bazel-bin/transfers --tree --pairs 2 > tree.jsonl
timeout 30m python3 -IB measure.py ./bazel-bin/transfers --pairs 2 > transfers.jsonl
```

Record the provider, toolchain, host and binary identity alongside the
output. Inspect the conditional verdict. Its foreign contracts belong to
the [nine file calls](../../linux/src/ffi.rt) and
[eight TLS calls](../../../fang-https-openssl/src/ffi.rt). The runnable
fixture neither proves those imports nor establishes a general filesystem
contract for Rattle.

## Separate public and private roots

The [rooted storage checks](https://github.com/hvckfy/Rattle-Fang/issues/807)
use the optional Linux adapter. Its foreign contracts leave the official
Rattle read and creation gates open. For a small static asset set shipped
with the application, embedding the files avoids the runtime tree contract.

The readiness listener accepts anonymous GET and HEAD under `/tree`.
The operator supplies a separate deployment with 0700 directories and
single-link 0400 regular files, all owned by the serving user. Keep
writers out of this deployment. Publish a new immutable tree and use a
fresh nonzero generation on replacement, including across restarts. The
fixture uses generation 1 for a disposable tree. Only private routes may
upload. They use application-selected numeric IDs in a different root.

`Files::download_path` charges the same permit as the private routes,
then retains at most 2048 raw path bytes, excluding the query. The worker
passes `Work::request_path()` to [Tree::lookup](../../linux/src/tree.rt).
Only the selected snapshot supplies bytes. Its tag identifies the version
and its resolved name selects the MIME type. An absent path can select
`fallback.html`. An unsafe lookup or missing directory index returns 404.
Directory listings are unavailable. A verified directory without a final
slash uses `Work::redirect_directory()`. The readiness owner inserts the
slash before the original query and validates the entire local 308 target
with Fang. A refused target or one over 2048 bytes returns 404.

## Scenarios

The [independent client](integration.py) runs each group on both TCP and
TLS. It sends HTTP/1.1 wire bytes and reads even a HEAD response to EOF.
All groups and all four disposable server processes must succeed.

- Exercise the public root, nested index, redirects, encoded names, MIME
  selection, missing paths, fallback, 304, 416 and single ranges. Reject
  traversal, long paths, unsafe entries and oversized versions. Cancel a
  stalled transfer and check shared capacity and open descriptors. Replace
  a name during a 70 MiB GET, finish the pinned version and verify that
  the old validator cannot select a range from the replacement.
- Delay an application grant, probe a fast route and reject competing file
  requests. A refusal sends no interim status and opens no draft. An
  accepted attempt sends one interim status and receives a split payload.
- Exercise real anonymous Linux drafts with length and incremental digest
  checks, incomplete uploads, collision, one-byte HTTP chunks, malformed
  later parts and invalid closing boundaries. Verify the final directory,
  file modes, untrusted filename handling and descriptor cleanup.
- Constrain regular-file writes in a dedicated server child to four bytes.
  Fail a longer upload after a partial write and require successful reuse
  for a smaller object. In a separate process cancel raw and multipart
  uploads after the interim response and inspect the live descriptor table.
- Replace the bootstrap path before publication. Require the retained
  directory to receive every object. Probe GET and HEAD with nonliteral
  aliases and range headers. Substitute symlinks, extra hard links, a
  FIFO, a directory and a writable file between requests. None may read
  or disclose the selected version. Recheck a range after restoration.
- Exercise in-memory short writes, write and seal failure, explicit
  discard, grant withdrawal, a multi-buffer upload and a subsequent GET.
  The witness in this fixture is for chunk ordering and error paths only.
- Hold storage during a TCP reset, explicit cancellation or real deadline
  expiry. A still-busy worker must retain capacity. Release the barrier
  and require all charges back. A separate barrier holds the acknowledgement
  **after** committing, so a lost response must preserve the published bytes.
- Compare 200, HEAD, 206, 304, 416, stale If-Range, validators, private
  cache policy, router security fields, attachment and checksum. Retire a
  mapped version during a stalled transfer. Unlink the old name before
  continuing to read the pinned version.
- Run an HTTP client that accepts only 204 after an upload and checks
  `X-RF-SHA256` on the download against routes with a configured
  `ResponsePolicy`. Compare the bytes, all checksum responses of both
  profiles and the count of hashed bytes. Require 422 for a wrong digest,
  400 for malformed input, 500 for a failed commit and 204 without
  publication for a discard. Repeat the cancellation group on these routes.
- Count backend reads around HEAD and conditional responses. Read all
  5 GiB through a fixed-size client buffer. Check a range above 4 GiB,
  pause a reader, disconnect early and confirm that capacity recovers.

## Measurement protocol

Use `--tree` for the separate lookup comparison. The fixed route
`/file/assets/object-804` selects ID 804 from the pinned assets directory.
`/tree/assets/object-804` resolves that same 70 MiB sparse file through
the public tree. Both use the same readiness owner, worker, stream sizes
and client without private credentials. Two pairs alternate the order
for each method and transport. One HEAD sample covers 64 fresh connections
after a warmup. It records individual durations, server CPU and medians,
and verifies that the backend performed no payload reads. These timings
include HTTP and any TLS handshake. GET uses the ordinary probes below.
Expect 16 `tree_sample` records and a final `complete` for two pairs.

### Private object comparison

The [paired driver](measure.py) compares full GETs in the same executable.
One arm uses ordinary synchronous streams with two request workers. The
other uses one readiness owner and one storage worker. Both allow one
file transfer at a time, read the same anonymous-data sparse fixture via
a pinned Linux descriptor in 256 KiB units and send the same representation
and 16 KiB HTTP units. The synchronous control selects only the two
benchmark objects. Both arms include the same private header policy and
validate all bytes. Startup, fixture creation and four ordinary warmups
precede each measurement.

For each transport and 100 MiB or 5 GiB payload, the two default pairs
alternate which engine starts first. Each sample has a fresh child process
and one independent ordinary client with up to 250 new connections per
second. The [wire client](loopback.py) checks status, metadata, length,
zero bytes and EOF. It does not retain a large representation. Run in
an isolated loopback namespace on an otherwise idle runner. The default
matrix transfers just over 40 GiB through loopback.

Keep only a successful run ending in `complete` with 16 samples for two
pairs. The JSON lines include raw ordinary latencies and per-cell medians.
Server process CPU includes all its threads, TLS and ordinary traffic.
Peak RSS is Linux VmHWM since startup. Throughput divides the complete
payload by elapsed GET time including connect, TLS, validation and EOF.
Nearest-rank p99 includes probes starting during the GET, even if they
finish later. Report the probe count because very short GETs can yield
few observations. There is no statistical regression threshold here.

This measures loopback delivery of sparse immutable objects. It does not
measure uncached disk throughput, durable publication, a WAN, upload
performance or a production application's scheduling. Keep these records
separate from [local storage measurements](../../../../benchmarks/optional/files.md).

## Debian comparison

The [16 samples and raw probe latencies](../../../../benchmarks/optional/file-transfers.jsonl)
came from an eight-vCPU Debian 13 VM on a Ryzen 7 5825U. Both modes
used the same fixture executable, private loopback network, system
OpenSSL 3.5.10 and Rattle `3237c1496`. Each cell gives the median of
the two runs. Probe counts can have half units.

| Listener | Object | Mode | MiB/s | CPU ms/MiB | Peak KiB | Ordinary p99 ms | Probes |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| TCP | 100 MiB | sync | 1257.2 | 0.844 | 6834 | 0.760 | 21 |
| TCP | 100 MiB | ready | 938.5 | 1.040 | 5758 | 0.405 | 26.5 |
| TCP | 5 GiB | sync | 1293.7 | 0.805 | 5754 | 1.129 | 974 |
| TCP | 5 GiB | ready | 883.6 | 1.116 | 5830 | 1.092 | 1412.5 |
| TLS | 100 MiB | sync | 851.2 | 1.553 | 10264 | 3.852 | 29 |
| TLS | 100 MiB | ready | 411.3 | 2.458 | 11378 | 3.720 | 59.5 |
| TLS | 5 GiB | sync | 731.1 | 1.795 | 10334 | 5.171 | 1685.5 |
| TLS | 5 GiB | ready | 385.0 | 2.623 | 11356 | 4.281 | 3227.5 |

For the 5 GiB object the readiness adapter delivered 884 versus 1,294
MiB/s on TCP and 385 versus 731 MiB/s over TLS. Server CPU per MiB
increased in both cases. The readiness listener kept accepting probes
during the transfer. Ordinary p99 was similar on TCP and lower over TLS
in these two pairs. The slower GETs overlapped more probes. The sample
counts and loopback workload limit generalization. Keep the synchronous
path available for throughput-sensitive deployments.

These are two complete server configurations. The synchronous listener
can run file writes and ordinary TLS handshakes on separate workers.
The readiness owner performs both socket operations and hands storage
work to another thread. At 5 GiB there are 20,480 storage blocks of
256 KiB and 327,680 full 16 KiB output units. The readiness listener
also enables TCP_NODELAY. Probe CPU is included up to GET completion,
while the last overlapping probe can finish later. TCP p99 changed
direction between pairs. Profiling is needed to separate copy, scheduling
and TLS costs.
