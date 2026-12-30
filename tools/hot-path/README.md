# Ordinary request path budget

This check measures what one ordinary keep-alive request uses and compares it with a reviewed [budget](budget.json). It finds growth that a source diff does not show, such as a rare branch or a whole function that the compiler inlined into the exchange loop. The [coding conventions](../../docs/CODE_STYLE.md#the-ordinary-request-path) say what to do when it fails.

The [workflow](../../.github/workflows/hot-path.yml) runs on GitHub-hosted Linux for each pull request that changes `src/`, the benchmark server or its build files. It is not a required check of the branch rules. To measure another commit, start the workflow with its full hash.

## What it measures

| Metric | Meaning |
| --- | --- |
| `code_lines` | Distinct 64-byte lines of machine code that a request runs. More lines need more of the instruction cache. |
| `instructions` | Instructions that a request runs in the server process. |
| `stack_bytes` | Sum of the stack frames on the deepest call path. The touched part of a worker stack stays in resident memory. |

The workloads are the `/plaintext` and `/json` routes of the [benchmark server](../../benchmarks/fang_server.rt), built with proofs and the release optimization. The server runs under Callgrind, a tool of Valgrind that emulates the processor and counts each instruction. Each value is the difference between 2,500 and 500 requests, divided by 2,000, so startup and shutdown do not count. The report uses the median of three repetitions. In the first runs, instructions differed by up to 10 between repetitions, code lines by up to 6, and the stack not at all.

A function counts when it is called for at least every second request, or when it makes such calls. This leaves out work that depends on time, such as the sweep of idle connections.

A pull request report also shows the functions that changed since the latest result of `master`: code lines used, code bytes, frame bytes and the number of places that call the function. `Gone from this path` usually means that the function became part of its caller.

## Limits

- Each emulated server has 60 seconds to announce its loopback port on stdout. The first line must contain `READY` and an ASCII decimal port from 1 to 65535, separated by spaces or tabs. The 128-byte limit includes LF or CRLF. Partial writes do not extend the deadline. Early exit, EOF, invalid output or timeout stops the measurement before any requests. Failure diagnostics include at most the last 4,096 bytes of the Callgrind log.
- A result inside the budget does not prove equal speed, and a larger one does not prove a slower server. The [controlled comparison](../../docs/benchmarks.md#controlled-comparison) decides about CPU per request, throughput and P99.
- The emulation does not show the kernel, waiting, lock contention, heap memory or the caches of a real processor.
- Request bodies, HTTP/2, TLS, WebSocket, deferred and streamed responses, and the code of an application are not measured.
- The values belong to the pinned compiler. Measure again and review the budget when the compiler pin changes.

## Files

- `hot_path.py` measures a server and checks a result. `test_hot_path.py` tests it without Valgrind.
- `loader.c` starts the static server under Valgrind. The Rattle runtime checks its stack at startup, and Valgrind maps the main stack in steps that this check does not accept.
- `budget.json` has the limits for each workload.
