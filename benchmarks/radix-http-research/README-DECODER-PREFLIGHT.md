# Decoder smoke only: #189 generator diagnosis

This owner-only historical research branch is a tiny standard-library
preflight. It executes no Fang or Axum server, workload, benchmark, offered
rate, indexed image, or performance comparison.

The original workload run 52009379354 retained eight qualified baseline-only
rows but refused all four instrumented decodes with identical 243-byte stderr
receipts. The independent tiny V2 run 52021963550 also refused: generator
exit zero and clean 2,321-byte trace; decoder natural exit 1, empty stdout,
76-byte stderr, EOF, no guard signal, observed in 3.202 seconds. The different
stderr bytes were deliberately never uploaded. No specific error content is
known, and neither run admitted the trace model.

Go 1.26.12 source (tag commit 2bab7dd73239631ce4e03c3bc847163ac9c931e9)
shows official binary distributions omit cmd/trace from pkg/tool. A missing
builtin is built and its executable cached by go tool before execution.
The original 1 MiB physical file limit applies to that frontend and its
descendants, not just stderr. Lazy build failure is a concrete plausible
mechanism, not proven cause of either earlier refusal. Even go tool -n may
build, so this workflow does not use it.

V4 separately builds the pinned standard-only cmd/trace in a bounded private
directory with offline modules, fresh cache/home/temp, a 128 MiB per-file
build cap, at most two build workers, and 420-second absolute observed build deadline (10-second version/info and 120-second list deadlines). Each phase starts the monotonic timer before spawn and has no wait grace; a natural status observed late is refused separately from guard termination. The canonical private GOROOT, GOVERSION and GOTOOLDIR version output is bound to the exact expected bytes/digest within 4,096 bytes and rechecked in retained evidence. The
prepared frontend must be byte-identical to V2. The actual configured
standard-only dependency DAG is closed, no CGo or module, under the canonical
installed GOROOT; all selected Go/assembly/header/embedded/source inputs and
the three build tools receive actual identities, and selected cmd/trace root
files plus the upstream launch/distribution policy sources must match
official Git blob pins. Dependency source rows are the observed selected installed source identities,
rehash-checked but not an independently immutable compiler action graph or
pre-pinned to every upstream Git file. No post-build configured list replay
is claimed.
Actual build info and decoder executable bytes, including whether the
executable exceeds the original 1 MiB file limit, are retained as sanitized
receipts. Private cache and temporary build directory must be removed.

Only that prepared executable is invoked directly with -d=parsed inside
the original unprivileged loopback-only namespace and the original decoder
environment, 128 MiB trace, 1 GiB parsed stream, 16 KiB lines, 8M events,
1 MiB file cap, and 120-second absolute monotonic deadline. The decoder
still needs natural zero exit, positive bounded stream, EOF, strict UTF-8,
zero stderr, and the same exact terminal three-marker/Sync model. No grace
interval, guard signal misclassification, or relaxed parser. Preparation
failure and natural decoder failure are different fixed receipt categories.
The private trace, decoder output, any stderr, paths and IDs are never
uploaded. Source, both executable identities, graph, reports and actual
namespace/owned private cleanup are rechecked before a verified outcome.

Even an admitted V4 smoke does not prove the cause of the earlier errors,
admit earlier workload traces, establish a wake-cluster cause or authorize
another measured run. No production code, proof policy or release gate changes.
