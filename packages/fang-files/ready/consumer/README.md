# Verify private transfers over HTTP and HTTPS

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
timeout 30m python3 -IB measure.py ./bazel-bin/transfers --pairs 2 > transfers.jsonl
```

Record the provider, toolchain, host and binary identity alongside the
output. Inspect the conditional verdict. Its foreign contracts belong to
the [eight file calls](../../linux/src/ffi.rt) and
[eight TLS calls](../../../fang-https-openssl/src/ffi.rt). The runnable
fixture neither proves those imports nor establishes a general filesystem
contract for Rattle.

## Scenarios

The [independent client](integration.py) runs each group on both TCP and
TLS. It sends HTTP/1.1 wire bytes and reads even a HEAD response to EOF.
All groups and both server exits must succeed.

- Delay an application grant, probe a fast route and reject competing file
  requests. A refusal sends no interim status and opens no draft. An
  accepted attempt sends one interim status and receives a split payload.
- Exercise real anonymous Linux drafts with length and incremental digest
  checks, incomplete uploads, collision, one-byte HTTP chunks, malformed
  later parts and invalid closing boundaries. Verify the final directory,
  file modes, untrusted filename handling and descriptor cleanup.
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
- Count backend reads around HEAD and conditional responses. Read all
  5 GiB through a fixed-size client buffer. Check a range above 4 GiB,
  pause a reader, disconnect early and confirm that capacity recovers.

## Measurement protocol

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
