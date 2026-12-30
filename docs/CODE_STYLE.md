# Writing and reviewing Fang code

These conventions cover Fang's own Rattle sources and optional packages. Use them for human review even when the [standalone linter](../tools/rattle-lint/README.md) cannot analyze a file. The compiler, proof targets and integration tests remain authoritative.

## Names and boundaries

| Declaration | Convention | Examples |
| --- | --- | --- |
| Modules, functions, methods, local bindings and fields | `snake_case` | `request_log`, `read_header`, `route_count` |
| Structs, enums, variants, traits and type aliases | `PascalCase` | `RouteGroup`, `WouldBlock`, `BodyReader` |
| Constants and immutable or mutable statics | `UPPER_SNAKE_CASE` | `MAX_HEADER_BYTES`, `DEFAULT_PORT` |

- Write English names that explain what a value means. Put units in the name when the type does not express them. A duration type is better than an unexplained integer; an integer wire field can use `timeout_ms` or `size_bytes`.
- Choose terms from the existing public API and the relevant protocol. Keep external method, wire, database, FFI and generated identifiers exactly as the contract requires. Do not copy their spelling into internal APIs without a reason.
- Keep a module focused on one responsibility. Use explicit error paths, represent bounds at the boundary, and avoid hidden allocation, I/O or synchronization in an opt-out or default path. No fixed maximum function or file length is a style requirement.
- Import the names needed by the file, preferably from their intended public module. Do not add a dependency just for naming or formatting, or use an import check as a substitute for compiler resolution.
- Do not silently rename a public declaration for style. Record the compatibility decision under the [versioning policy](VERSIONING.md) and run its actual API checks. Keep release tags and published source immutable.
- Avoid repository-wide mechanical formatting in feature PRs. Keep a cleanup scoped to one subsystem and preserve existing proof, behavior and benchmark evidence.

## The ordinary request path

An ordinary request is a buffered HTTP/1 request on a kept connection that a handler answers at once. Its path goes from the worker loop through reading, dispatch and serialization to the socket write. Most of it is in `src/pool.rt`, `src/lib.rt`, `src/routing.rt` and `src/protocol.rt`.

**Why it needs care.** The compiler decides which functions become part of their caller. Code for a rare case can end up inside a hot function, and a change can make the compiler inline a function that the change does not touch. Then each request runs through more machine code, and a larger stack frame stays on every worker while a handler runs. Tests and the source diff do not show this.

For example, [#531](https://github.com/hvckfy/Rattle-Fang/pull/531) did not edit `read_head` or `read_body`, but the compiler inlined both into `Pool::exchange_from`. [#571](https://github.com/hvckfy/Rattle-Fang/pull/571) keeps them separate. All values are for ordinary requests that do not use the new feature:

| Revision | `exchange_from` code | Its stack frame | CPU per request | Resident memory |
| --- | ---: | ---: | ---: | ---: |
| Before #531 | 9,886 bytes | 2,392 bytes | | |
| #531 | 27,454 bytes | 5,848 bytes | +1.14% | +7.8% |
| #531 with #571 | 11,329 bytes | 2,520 bytes | +0.6% | +1.1% |

[#573](https://github.com/hvckfy/Rattle-Fang/pull/573) then moved rare branches out of routing and response code. The deepest stack of a `/plaintext` request, in version 1 of the budget check, fell from 11,200 to 9,744 bytes. CPU per request fell below its value before #531, by 0.34% and 0.90% in two comparisons, and resident memory is 1.3% above it. `exchange_from` itself grew to 19,312 bytes, so judge the whole path and not one function.

### Rules

- Put code that only an error, an optional policy or a special response needs into its own private function. Streamed, deferred and WebSocket responses are special.
- A feature that is off adds at most one check to an ordinary request. It does not wrap the ordinary result in a new type.
- If one guard decides whether to call such a function, name in it every case that the function handles. Test each case on its own, because a missing one fails silently.
- Add `#[inline(never)]` only when the disassembly of a build shows that the compiler inlines the function, and state the reason in a comment. The hint adds a call, so measure it before you use it on a function that every request calls. The [API check](../CONTRIBUTING.md) admits it only on private functions and admits no other code generation hint.

### When the budget check fails

The [budget check](../tools/hot-path/README.md) measures the machine code, instructions and stack of one ordinary request.

1. Open the summary of the **Ordinary request path** workflow. It lists the functions of `/plaintext` that grew, appeared or are gone. The [version 2 diagnostic](../tools/hot-path/README.md#version-2-diagnostic) below it lists them for each workload, but does not decide the check. If one is gone and its caller grew, the compiler may have inlined it. The name alone does not show that: the function can also have another name, or the request no longer calls it. Check the disassembly of the build.
2. Ask whether every ordinary request needs the added code. If not, move it out as the rules above describe, push, and compare the report again.
3. Add the `benchmark-controlled` label and get two [controlled comparisons](benchmarks.md#controlled-comparison). Compare CPU per request, requests per second, P99 and resident memory.
4. If one metric improves and another gets worse, leave the change out. Open an issue with the numbers and both runs.
5. Raise the [budget](../tools/hot-path/budget.json) only for code that ordinary requests need. Do it in the same pull request, and link both comparisons and the reason. Lower the budget when a value drops for good.

Do not raise the budget only to make the check pass, add a hint without a measurement, or claim a speedup from this check alone. It does not see the kernel, locks, heap memory or latency.

## What review checks

1. Check actual behavior, names, error handling, resource limits and the public contract against the issue and the [project standards](../AGENTS.md). Cover malformed inputs, cancellation and ownership changes where applicable. Review generated, inherited trait and foreign ABI names as contracts, not ordinary rename candidates.
2. Review exact proof assumptions and build flags in the changed target and its consumers. Inspect additions or widening in `axioms` and `unproved`, changes to `proved`, `proves_on_build` and `fallback`, new external interfaces, removed proof targets and CI event/path/condition changes. A lexical finding is a request for review, not evidence that a program is verified or insecure.
3. Keep the existing proof/toolchain gates enabled. Check the exact hosted job steps and verdict for the affected entry point, including a real service or consumer when the issue requires it. A skipped job or unrelated success is not a pass.
4. Distinguish tool coverage from clean code. The current lint rules cover a documented lexical subset. In `declaration-headers-only` files, the tool checks selected top-level function/module/type/constant names and the final newline, not their fields, variants, methods, parameters, contracts or bodies. Opaque macro bodies and unsupported syntax are not a clean bill of health. Check contracts, field/parameter names, immutable bindings, imports and semantic consistency manually when the tool does not check them.
5. For a change to the ordinary request path, check what it adds to a request that does not use the new feature. A raised budget needs the evidence that [the procedure](#when-the-budget-check-fails) names.
6. Explain any unavoidable exception with its exact path, rule, symbol, external obligation or linked follow-up. Broad exceptions, newly skipped files or weaker proof settings require explicit maintainer review; a candidate's own exemption is not approval.

## Reviewing an existing deviation

First ask whether the spelling is part of a public or external contract. If it is internal, prefer a small change with the relevant hosted tests. If the change crosses an API boundary or affects proof scope, open a separate issue that names the exact declaration, impact and acceptance evidence. An unsupported syntax category is a tool-coverage issue, not a request to rewrite correct code to match the scanner.
