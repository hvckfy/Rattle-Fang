# Decoder smoke only: #189 generator diagnosis

This immutable research branch answers one narrow question: whether the pinned
Go 1.26.12 parsed-trace decoder can admit a tiny, independent standard-library
trace in the same unprivileged, loopback-only hosted environment as the
original diagnostic. No Fang server, U/I workload, indexed image, Axum,
benchmark, offered-rate selection, or performance comparison is executed.

The original run 52009379354 retained eight qualified baseline-only rows, but
all four instrumented decodes refused. Each retained decoder stderr receipt
had the same 243-byte size and SHA-256, with raw content intentionally absent.
That is an established refusal condition, not an identified underlying error.
Go 1.26.12 accepts the original `go tool trace -d=parsed` invocation.

This smoke preserves the original exact decoder environment, limits, timeout,
natural zero exit, positive bounded parsed stream, strict UTF-8/line boundaries
and zero stderr. The monotonic deadline is checked at EOF and after natural
wait; no grace period or late observation is admitted. Natural status observed
before any guard signal is distinguished from guard termination. Distinct Sync
and marker events must fit the total event count. No raw trace, stderr,
decoded lines, absolute paths, process IDs, or goroutine IDs are uploaded.
A parser refusal cannot become an admitted decoder.

A prepared build is from an isolated explicit Go source with the pinned
toolchain, standard-only dependency roster, no module and no CGo. Build info
must include one exact root path row. The resolved Go frontend and actual
smoke executable bytes are identified and rechecked with the current source,
normalized graph and final report. This does not independently identify the
inner cmd/trace executable. Actual absence of the private build and smoke
directories is required at final verification. Only the sanitized package
graph and receipts are retained. The tiny smoke is not the workload trace
model. Even a successful
smoke does not admit the original four failed traces, establish the cause of
late wake clusters, or authorize another measured run. Further work must
first inspect this exact result and separately review the relevant correction.

The workflow is research-only, owner-only, and never a merge candidate.
