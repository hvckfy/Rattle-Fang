# Ordinary request path budget

This check measures what one ordinary keep-alive request uses and compares it with a reviewed [budget](budget.json). It finds growth that a source diff does not show, such as a rare branch or a whole function that the compiler inlined into the exchange loop. The [coding conventions](../../docs/CODE_STYLE.md#the-ordinary-request-path) say what to do when it fails.

The [workflow](../../.github/workflows/hot-path.yml) runs on GitHub-hosted Linux for each pull request that changes `src/`, the benchmark server or its build files. It is not a required check of the branch rules. To measure another commit, start the workflow with its full hash.

There are two versions of the measurement, and their values must not be compared or mixed:

| Version | Tool | Role |
| --- | --- | --- |
| 1 | `hot_path.py` | The gate. Only its values are compared with the budget. |
| 2 | `diagnostic.py` | A [diagnostic](#version-2-diagnostic) from the same profiles. It has no budget and never decides the check. |

## What version 1 measures

| Metric | Meaning |
| --- | --- |
| `code_lines` | Distinct 64-byte lines of machine code that a request runs. More lines need more of the instruction cache. |
| `instructions` | Instructions that a request runs in the server process. |
| `stack_bytes` | Sum of the stack frames on the deepest call path. The touched part of a worker stack stays in resident memory. |

The workloads are the `/plaintext` and `/json` routes of the [benchmark server](../../benchmarks/fang_server.rt), built with proofs and the release optimization. The server runs under Callgrind, a tool of Valgrind that emulates the processor and counts each instruction. Each value is the difference between 2,500 and 500 requests, divided by 2,000, so startup and shutdown do not count. The report uses the median of three repetitions. In the first runs, instructions differed by up to 10 between repetitions, code lines by up to 6, and the stack not at all.

A function counts when it is called for at least every second request, or when it makes such calls. This leaves out work that depends on time, such as the sweep of idle connections.

A pull request report also shows the functions that changed since the latest result of `master`: code lines used, code bytes, frame bytes and the number of places that call the function. `Gone from this path` does not show the reason: the compiler can have inlined or renamed the function, or the request no longer calls it. The disassembly of the build shows which.

## Version 2 diagnostic

Version 2 corrects the definitions that [#579](https://github.com/hvckfy/Rattle-Fang/issues/579) names. The report shows both workloads.

- **Growth.** Every value starts from the signed difference between the two profiles, for every function, address and call in either of them. A count that falls is negative.
- **Ordinary functions.** A call is frequent if it grows by at least 0.5 for each request. A function is ordinary if it is on either side of a frequent call, or if the signed growth of the calls from all other functions adds up to that rate. Two callers with 0.3 calls per request each are enough.
- **Instructions.** The report gives the signed sum for the ordinary functions and, separately, for all other observed functions. Together they are all counted instructions.
- **Code lines.** Distinct 64-byte lines of ordinary functions with an instruction that runs for at least every second request. This does not count executed bytes or cache misses.
- **Stack estimate.** It follows the frequent calls. If no other function calls an ordinary function frequently, it also follows every call to it that grows and comes from an ordinary function. Without such a call, the function starts its own path. Functions that can call each other form one group, which counts each frame once. The sum of a group is a conservative estimate and not a simple path. It does not bound recursion that enters a function again.
- **Finite work.** The estimate walks the graph once for each function. It refuses a graph with more than 2,000 functions or 20,000 calls.
- **Code bytes.** The size of a function up to the end of its last listed instruction. This includes padding or data before the next function. Version 1 stops at the start of that instruction.
- **Repetitions.** Each metric takes its value and its details from the repetition with its median. The first one wins a tie.

`diagnostic.json` keeps the details of every repetition and, in `chosen`, the repetition for each metric. Before a report, the tool computes the metrics, the stack path and `chosen` again from these details and refuses a record that differs. An earlier record that is missing or refused is reported as not comparable.

### Before version 2 can become the gate

Version 2 has no reviewed limits. A successful run, or values that fit the version 1 budget, do not show that it is safe as a gate. A change of the budget to version 2 first needs both of these, reviewed in their own pull request:

1. A calibration of the baseline: repeated version 2 measurements of `master`, with limits derived from them.
2. An A/A control: repeated measurements of one identical server image, which show how much the values differ without a change.

## Limits

- A result inside the budget does not prove equal speed, and a larger one does not prove a slower server. The [controlled comparison](../../docs/benchmarks.md#controlled-comparison) decides about CPU per request, throughput and P99.
- The emulation does not show the kernel, waiting, lock contention, heap memory or the caches of a real processor.
- Request bodies, HTTP/2, TLS, WebSocket, deferred and streamed responses, and the code of an application are not measured.
- The values belong to the pinned compiler. Measure again and review the budget when the compiler pin changes.

## Files

- `hot_path.py` measures a server and checks a result. `test_hot_path.py` tests it without Valgrind.
- `diagnostic.py` computes version 2 from the profiles of `hot_path.py` and uses its parsers. `test_diagnostic.py` tests it.
- `loader.c` starts the static server under Valgrind. The Rattle runtime checks its stack at startup, and Valgrind maps the main stack in steps that this check does not accept.
- `budget.json` has the limits for each workload.
