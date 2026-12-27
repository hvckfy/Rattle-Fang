# Ordinary request path budget

This check measures what one ordinary keep-alive request uses and compares it with a reviewed [budget](budget.json). It finds growth that a source diff does not show, such as a rare branch or a whole function that the compiler inlined into the exchange loop. The [coding conventions](../../docs/CODE_STYLE.md#the-ordinary-request-path) say what to do when it fails.

The [workflow](../../.github/workflows/hot-path.yml) runs on GitHub-hosted Linux for each pull request that changes `src/`, the benchmark server or its build files. It is not a required check of the branch rules. To measure another commit, start the workflow with its full hash.

## What it measures

| Metric | Meaning |
| --- | --- |
| `code_lines` | Distinct 64-byte lines that hold an instruction which runs for at least every second request. It counts lines, not executed bytes or cache misses. More lines need more of the instruction cache. |
| `instructions` | Sum of all instructions of the ordinary functions, divided by the number of requests. |
| `stack_bytes` | Estimate of the deepest stack: the sum of the frames on the deepest path of ordinary calls. The touched part of a worker stack stays in resident memory. |

The workloads are the `/plaintext` and `/json` routes of the [benchmark server](../../benchmarks/fang_server.rt), built with proofs and the release optimization. The server runs under Callgrind, a tool of Valgrind that emulates the processor and counts each instruction. Each value is the difference between 2,500 and 500 requests, divided by 2,000, so startup and shutdown do not count. Each metric is the median of three repetitions. The report takes the stack path from the repetition with the median stack, and the functions from the repetition with the median code lines. If several repetitions have the median, the first one counts. In the first runs, instructions differed by up to 10 between repetitions, code lines by up to 6, and the stack not at all.

### Ordinary functions

A function counts when all its callers together call it for at least every second request. Two callers with 0.3 calls per request each are enough. A function also counts when it makes one call that is that frequent, because the loop of a worker starts only once. Other work is left out, because it can depend on time, such as the sweep of idle connections.

### Stack estimate

The estimate follows the calls that happen for at least every second request. If a function reaches that rate only through the sum of its callers, the estimate follows its calls from all callers that are ordinary functions.

Functions that can call each other form one group, and the estimate adds the frame of each member once. Such a group can give more than any real path that enters each function once, but never less. Recursion that enters a function again needs more stack than the estimate, so this is not a limit for a safe stack size. The estimate visits the call graph once for each function and does not depend on the order of the calls.

### Report

The report shows the details of each workload that exceeds its budget, or of `/plaintext` if none does. A pull request report lists the functions that changed since the latest result of `master`:

- Code lines used, as in the metric `code_lines`.
- Code bytes: the size of the whole function in the binary, with the padding before the next function. A request can run only a part of it.
- Frame bytes, including the return address.
- Call sites: the number of places in the binary that call the function.

`Gone from this path` does not show the reason. The compiler can have inlined or renamed the function, or the request no longer calls it. The disassembly of the build shows which.

### Versions

A result has the version of these definitions. `check` fails if the current result has another version or form. If only the earlier result does, the report says that it is not comparable, and the budget still applies. Raise `VERSION` in `hot_path.py` when a definition changes, and compare the old and new values from the same profiles. The workflow keeps them for 14 days in the artifact `hot-path-profiles`.

Version 2 introduced the sum over all callers, the groups and the details from the matching repetition.

## Limits

- A result inside the budget does not prove equal speed, and a larger one does not prove a slower server. The [controlled comparison](../../docs/benchmarks.md#controlled-comparison) decides about CPU per request, throughput and P99.
- The emulation does not show the kernel, waiting, lock contention, heap memory or the caches of a real processor.
- Request bodies, HTTP/2, TLS, WebSocket, deferred and streamed responses, and the code of an application are not measured.
- The values belong to the pinned compiler. Measure again and review the budget when the compiler pin changes.

## Files

- `hot_path.py` measures a server and checks a result. `test_hot_path.py` tests it without Valgrind.
- `loader.c` starts the static server under Valgrind. The Rattle runtime checks its stack at startup, and Valgrind maps the main stack in steps that this check does not accept.
- `budget.json` has the limits for each workload.
