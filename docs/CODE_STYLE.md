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

## What review checks

1. Check actual behavior, names, error handling, resource limits and the public contract against the issue and the [project standards](../AGENTS.md). Cover malformed inputs, cancellation and ownership changes where applicable. Review generated, inherited trait and foreign ABI names as contracts, not ordinary rename candidates.
2. Review exact proof assumptions and build flags in the changed target and its consumers. Inspect additions or widening in `axioms` and `unproved`, changes to `proved`, `proves_on_build` and `fallback`, new external interfaces, removed proof targets and CI event/path/condition changes. A lexical finding is a request for review, not evidence that a program is verified or insecure.
3. Keep the existing proof/toolchain gates enabled. Check the exact hosted job steps and verdict for the affected entry point, including a real service or consumer when the issue requires it. A skipped job or unrelated success is not a pass.
4. Distinguish tool coverage from clean code. The current lint rules cover a documented lexical subset. In `declaration-headers-only` files, the tool checks selected top-level function/module/type/constant names and the final newline, not their fields, variants, methods, parameters, contracts or bodies. Opaque macro bodies and unsupported syntax are not a clean bill of health. Check contracts, field/parameter names, immutable bindings, imports and semantic consistency manually when the tool does not check them.
5. Explain any unavoidable exception with its exact path, rule, symbol, external obligation or linked follow-up. Broad exceptions, newly skipped files or weaker proof settings require explicit maintainer review; a candidate's own exemption is not approval.

## Reviewing an existing deviation

First ask whether the spelling is part of a public or external contract. If it is internal, prefer a small change with the relevant hosted tests. If the change crosses an API boundary or affects proof scope, open a separate issue that names the exact declaration, impact and acceptance evidence. An unsupported syntax category is a tool-coverage issue, not a request to rewrite correct code to match the scanner.
