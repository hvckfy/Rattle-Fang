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
| `code_lines` | Distinct 64-byte lines of machine code that a request runs. This approximates instruction cache demand. It cannot measure cache residency or misses. |
| `instructions` | Instructions that a request runs in the server process. |
| `stack_bytes` | Sum of the stack frames on the deepest call path. The frame estimate is a proxy for stack demand. It cannot measure resident pages or RSS. |

The workloads are the `/plaintext` and `/json` routes of the [benchmark server](../../benchmarks/fang_server.rt), built with proofs and the release optimization. The server runs under Callgrind, a tool of Valgrind that emulates the processor and counts each instruction. Each value is the difference between 2,500 and 500 requests, divided by 2,000, so startup and shutdown do not count. The report uses the median of three repetitions. In the first runs, instructions differed by up to 10 between repetitions, code lines by up to 6, and the stack not at all.

A function counts when it is called for at least every second request, or when it makes such calls. This leaves out work that depends on time, such as the sweep of idle connections.

A pull request report also shows the functions that changed since the latest result of `master`: code lines used, code bytes, frame bytes and the number of places that call the function. `Gone from this path` does not show the reason: the compiler can have inlined or renamed the function, or the request no longer calls it. The disassembly of the build shows which.

## Version 2 diagnostic

Version 2 corrects the definitions that [#579](https://github.com/hvckfy/Rattle-Fang/issues/579) names. The report shows both workloads.

- **Growth.** Every value starts from the signed difference between the two profiles, for every function, address and call in either of them. A count that falls is negative.
- **Ordinary functions.** A call is frequent if it grows by at least 0.5 for each request. A function is ordinary if it is on either side of a frequent call, or if the signed growth of the calls from all other functions adds up to that rate. Two callers with 0.3 calls per request each are enough.
- **Instructions.** The report gives the signed sum for the ordinary functions and, separately, for all other observed functions. Within one repetition the exact sums cover every counted instruction. The independently selected medians may come from different repetitions, so adding them need not give the median of the total.
- **Code lines.** Distinct 64-byte lines of ordinary functions with an instruction that runs for at least every second request. This does not count executed bytes or cache misses.
- **Stack estimate.** It follows the frequent calls. If no other function calls an ordinary function frequently, it also follows every call to it that grows and comes from an ordinary function. Without such a call, the function starts its own path. Functions that can call each other form one group, which counts each frame once. The sum of a group is a conservative estimate and not a simple path. It does not bound recursion that enters a function again.
- **Finite work.** The estimate walks the graph once for each function. It refuses a graph with more than 2,000 functions or 20,000 calls.
- **Code bytes.** The extent runs from the symbol address through the last listed instruction byte. Listed padding and data count. An unlisted gap after the last instruction and before the next symbol contributes nothing. Version 1 stops at the last instruction’s start. This explanatory size is independent of the count of distinct executed lines.
- **Missing evidence.** The diagnostic requests full instruction bytes, including zeroes. It refuses truncated rows, duplicate starting addresses, overlapping definitions and gaps inside a listing. With no listing for an ordinary function, its size, frame and call sites are unavailable. An unavailable frame in any repetition makes the workload’s stack median unavailable. The report displays these values as n/a, so a measured zero remains distinct, and names the functions without a frame.
- **Frames.** A frame is the return address and everything that the first 40 instructions reserve before the first call. An alignment of the stack counts with its largest possible gap. The check of the stack limit in `%r15`, a release, and the load of the earlier pointer after an alignment reserve nothing. Any other change of the stack pointer, such as by a register or in a loop, makes the frame unavailable. So does a later reservation that is larger than those of the first instructions. A smaller or equal one counts as the same frame after a release. Within a straight-line fragment the diagnostic also checks the sum of observed reservations less releases. It starts a new fragment at an unconditional jump or return and does not reconstruct control flow. Neither applies if the profiles show that the instruction did not run. A later `push` does not count.
- **Repeated local names.** Separate definitions may share a name if each has a complete, disjoint listing. The profiles combine calls by name. The diagnostic attributes size, frame and static call sites to one definition only when all instruction addresses observed for that name across the twelve profiles match instruction starts in that definition and all named direct calls resolve to known entry addresses. Otherwise its size and call sites remain unavailable. Its frame is then the largest one of the definitions that ran, if every observed address is an instruction start in one of them and all their frames are known. Instruction growth and executed lines still include every observed address.
- **Repetitions.** Each metric takes its value and details from its own median repetition. Both instruction counts use the exact signed numerators over the same 2,000 additional requests. Selection precedes rounding for display. The first repetition wins an exact tie.

`diagnostic.json` keeps the details of every repetition and, in `chosen`, the repetition for each metric. Before a report, the tool computes the metrics, the stack path and `chosen` again from these details and refuses a record that differs. An earlier record that is missing or refused is reported as not comparable.

The fixed input inventory stores 14 SHA-256 digests covering the server ELF, the complete disassembly and all twelve named Callgrind profiles. The report identifies the canonical record by its SHA-256, excluding the digest field itself. Before publishing, the workflow measures the same local inputs again and checks the full record. It uploads only the JSON and Markdown summaries. A downloaded record allows consistency checks but cannot reproduce raw measurements or establish the origin of its own digests. The version 2 fixture tests are mandatory. The report is optional and its values never decide the version 1 budget. If it fails, the job shows a warning, and the step summary and `diagnostic.md` say that there is no report.

### Before version 2 can become the gate

Version 2 has no reviewed limits. A successful run, or values that fit the version 1 budget, do not show that it is safe as a gate. A change of the budget to version 2 first needs both of these, reviewed in their own pull request:

1. A calibration of the baseline: repeated version 2 measurements of `master`, with limits derived from them.
2. An A/A control: repeated measurements of one identical server image, which show how much the values differ without a change.

## Limits

- Each emulated server has 60 seconds to announce its loopback port on stdout. The first line must contain `READY` and an ASCII decimal port from 1 to 65535, separated by spaces or tabs. The 128-byte limit includes LF or CRLF. Partial writes do not extend the deadline. Early exit, EOF, invalid output or timeout stops the measurement before any requests. Failure diagnostics include at most the last 4,096 bytes of the Callgrind log.
- A result inside the budget does not prove equal speed, and a larger one does not prove a slower server. The [controlled comparison](../../docs/benchmarks.md#controlled-comparison) decides about CPU per request, throughput and P99.
- The emulation does not show the kernel, waiting, lock contention, heap memory or the caches of a real processor.
- Request bodies, HTTP/2, TLS, WebSocket, deferred and streamed responses, and the code of an application are not measured.
- The values belong to the pinned compiler. Measure again and review the budget when the compiler pin changes.

## Files

- `hot_path.py` measures a server and checks a result. `test_hot_path.py` tests it without Valgrind.
- `diagnostic.py` computes version 2 from the profiles of `hot_path.py` and uses its parsers. `test_diagnostic.py` tests it.
- `loader.c` starts the static server under Valgrind. The Rattle runtime checks its stack at startup, and Valgrind maps the main stack in steps that this check does not accept.
- `budget.json` has the limits for each workload.
