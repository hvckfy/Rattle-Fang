# Fang's native naming and coverage checker (0.1.0, experimental)

Standalone native Rattle executable and reusable lint library. No Fang core or runtime dependency, new external parser, or FFI. Pinned Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1. This is a conservative **lexical subset**, not the compiler, formatter, proof checker, semantic name resolver or production quality gate. It never writes source, expands macros, or offers automatic fixes. Hosted CI only under the repository's build policy.

The pinned upstream [compiler parser](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/compiler/syntax) and [formatter](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/tools/format) have exact syntax spans; the formatter also documents refusal cases. Both compiler syntax and format targets use `proves_on_build=False`, front compiler logic and eight threads; syntax is marked large. Linking them into this small standalone tool was not selected without new dependency/hosted resource review. The lexer instead conservatively recognizes an explicitly smaller grammar. Upstream [AnTT marker inventory](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/compiler/syntax/src/glance.rt) informs whole-file unsupported detection, including the `for` + quoted-literal form.

## CLI

Use this repository's `//:rattle_lint_cli` Bazel target and `bazel-bin/rattle_lint_cli` executable. [RattleKit v0.2.0](https://github.com/ohernandezdev/rattlekit/tree/v0.2.0) provides a different `rattle-lint` command on `PATH`; do not substitute it for Fang's checker in CI or when reproducing findings.

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:rattle_lint_cli
bazel-bin/rattle_lint_cli --config exemptions.tsv src/lib.rt src/mod.rs
```

The existing independent tool module uses the pinned compiler; the above command is for the hosted setup. Supply exact relative source paths from a stable trusted checkout. Paths are sorted, duplicate paths rejected, output identifies path, line and one-based **UTF-8 byte column**, severity, stable rule ID, exact symbol and message. A per-file coverage summary includes names examined, opaque groups, skipped contexts, findings and explicit suppressions. The skipped-context counter counts only explicit skips the scanner recognizes, not every unsupported declaration or binding. Immutable bindings, parameters and fields are outside the initial name checks even when this counter is zero. No raw file contents or unbounded error text printed. Exit 0 means no findings within the supported subset, not compiler validity; exit 1 means definite enabled findings; exit 2 means invalid, unsupported or explicitly excluded coverage, including bounded inventory failure. Exit 2 takes precedence when multiple inputs are supplied. Do not treat unsupported/excluded as an accepted full lint.

## Initial supported subset

**Rust lexical subset (`coverage=supported-subset`).** Explicit crate-level `#![dialect(Rust)]` .rt files and implicit Rust .rs files use the declaration and binding checks below. Proof/ghost/AnTT markers outside opaque groups, unknown Unicode identifier/punctuation forms, ambiguous/unbalanced lexical delimiters or incomplete literals produce **whole-file unsupported coverage** rather than partial naming findings. UTF-8 is validated; quoted/byte/raw string and character/lifetime boundaries, line comments and nested block comments are recognized. Attributes and balanced macro rules/invocation bodies are opaque and counted, never analyzed as source declarations. Lexer/parser ambiguities inside those groups also fail closed. No language syntax, duplicate declaration, import, shadowing, semantic binding, dead-code, or macro-expanded name claims. The normal compiler remains authoritative.

**Common Rattle declaration headers (`coverage=declaration-headers-only`).** An .rt file with no explicit dialect marker, or the literal initial `#![dialect(Rattle)]`, is eligible for a separately reported, narrower check. This does not resolve inherited module dialects. The subset accepts simple/flat grouped imports, simple visibility, selected known attributes (`total`, `partial`, `never_panics`, `test`, `cfg(test)`, built-in derives), simple modules, non-generic struct/enum item names, literal-initialized constants and free-function headers. For functions, balanced parameter groups, a bounded subset of reference/slice/path/generic result types, and repeated named or anonymous `requires`/`ensures` clauses before the actual body are recognized. Only these item names (RL001–RL003) and final newline (RL004) are checked. Fields, variants, imports, labels, parameters, contracts, function bodies, nested modules and simple inherent implementation bodies are opaque. Trait/generic implementations, custom attributes, aliases/nested import trees, unknown boundaries and unsupported top-level items invalidate the whole file and discard earlier potential findings. A file with no checked declaration is not silently marked covered. This is not a syntax-validity, macro-expansion or proof verdict.

| Rule | Definite lexical name/context |
| --- | --- |
| RL001 | snake_case function/method/module declarations and simple explicitly mutable bindings (`let mut name: ...`, `let mut name = ...`); leading underscores allowed, no interior repeated/trailing underscore. |
| RL002 | PascalCase struct/enum/trait/type declarations and simple enum variant lists without discriminants or ambiguous groups. Acronyms/digits allowed; no underscores. |
| RL003 | UPPER_SNAKE_CASE named constant/static declarations with type/initializer separator; leading underscores allowed, no interior repeated/trailing underscore. |
| RL004 | Nonempty supported source ends in LF. |
| RL090 | Unsupported coverage warning; no naming findings from that file. |
| RL091 | Invalid UTF-8/NUL source, path/config or unavailable/unsafe file error. |
| RL092 | Explicit resource bound exceeded. |

Only unambiguous lexical declaration prefixes and simple enum bodies are checked; generic/trait impl headers and foreign ABI/export names are skipped and counted, rather than incorrectly requiring external contractual names to change. Inherent methods in simple non-generic impl blocks are included; general pattern bindings, parameters, complex enum variants, fields, imported names, generated macros and external implementations are not interpreted. Existing public API names are not automatically changed. Later semantic checks need a reviewed parser and independent evidence; later proof/FFI-policy comparisons are review warnings, not proofs or a substitute for existing CI.

Resource caps: source 1 MiB/file, 200,000 tokens, group/comment nesting 128, 4096 findings/file, config 64 KiB/1024 entries/256-byte rationale, 4096 files, 64 MiB total source, 100,000 total diagnostics/suppressions. Paths ≤1024 bytes and 64 components, relative ASCII alphanumeric/underscore/hyphen/dot/slash only; no absolute paths, traversal, empty component, glob, backslash, control characters or duplicate inputs. Reads check observed parent and final symlinks, directory/file kinds, and byte bounds; no special files opened. The findings cap counts every RL001–RL004 finding in a file before suppression, so an exemption never makes room for another finding. A file with exactly 4096 is reported in full; one more replaces the file's findings with a single RL092 at the first finding over the cap, and the exit status is 2. The 100,000 total also counts findings and suppressions together. This is a stable-checkout assumption, not a race-free filesystem sandbox against concurrent replacement.

## Explicit exemptions

UTF-8 tab-separated configuration: one exact path, stable rule ID, exact symbol (including raw identifier prefix), and nonempty printable ASCII rationale. Blank lines and lines beginning with `#` ignored. No globs, duplicate keys, empty reason, coverage-warning suppression or broad rule toggle. RL000 with symbol `-` excludes one exact generated/vendor file, visibly records the reason and retains exit 2; RL004 uses symbol `-` for a final-newline exemption. No suppressions supplied by default.

```text
src/legacy.rt	RL001	ExternalABI	external interface spelling, issue #123
generated/schema.rs	RL000	-	deterministically generated upstream, issue #123
```

A matching finding is rendered as suppressed with the exact rationale, never silently discarded. Trusted CI applies the reviewed base configuration to both revisions; a candidate-proposed exemption requires separate review.

## Evidence and next milestone

The [initial pinned hosted run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51347201233) completed the standalone proof-enabled build (90 Bazel actions), native fixtures and actual CLI exit/output checks at revision `507bec41fbe8020ed7ac665b5dfcc78054238097`. It tested the tool, not the repository-wide quality of Fang sources.

Dedicated hosted Ubuntu 24.04 proof-enabled CLI/library/fixture builds (fallback disabled) and finite unit/CLI negative tests for comments/literals/raw delimiters, opaque macros, unsupported proof/dialect text, invalid or limited inputs, exact suppression, naming diagnostics, duplicate paths/config and special-file/symlink refusal. These checks do not prove full grammar equivalence or semantic correctness. The [coding conventions](../../docs/CODE_STYLE.md) and trusted changed-file review cover how to handle findings, literal proof-policy changes and gaps in coverage. No source cleanup or public API rename is part of this initial tool.

## Read-only repository inventory

The hosted tool workflow uses the native CLI to report each tracked `.rt` or `.rs` at the named source commit. A Python standard-library CI helper materializes only regular Git blobs into a temporary directory through one `git cat-file --batch` process, validates the CLI's exit code against every file's coverage row, and publishes JSON with the source commit, tool commit and binary digest, Git blob IDs, coverage and diagnostics. The report groups definite RL001–RL004 findings separately from RL090–RL092 coverage diagnostics and explicit suppressions, by subsystem, rule and severity. Package and tool subdirectories are separate groups. The report is descriptive, not a grandfathering list or approval of unsupported files. The helper asks for one blob at a time and checks its ID, type and size within the first 128 bytes of the reply, before it reads the rest: at most 1 MiB per blob and 64 MiB per snapshot, and all waits for Git replies in one snapshot share a budget of 60 seconds. This is not a limit on the total time: writing files, the final wait for Git and cleanup can add to it. It caps raw tree output at 16 MiB, native output at 8 MiB per 64 paths and 64 MiB total, and aggregate findings/suppressions at 100,000. Unrepresentable paths, missing rows, missing, malformed or truncated blob replies, incomplete output and size limits fail the inventory instead of silently omitting sources. The public CLI and Fang consumers do not depend on Python. See [Fang coding and review conventions](../../docs/CODE_STYLE.md).

### Narrow `proof` value context in Rust-style input

A direct, optionally mutable `let proof = <literal>;` in a brace group is an ordinary binding. The same spelling used as a whole positional argument in a directly nested call in that same group is recognized as a value, not as embedded AnTT. This is a conservative lexical exception, not name or type resolution. Expressions, unknown scopes, nonliteral initializers and genuine proof constructs are not declared clean by this exception. No fixture or path is exempted.

The hosted workflow retains `reference-842636c2.json` for direct comparison with the first full tracked-source census. Compare both exact source SHA and per-path blob IDs before attributing a change to tool coverage.

## Trusted changed-source review

See the [reviewer guide](ci/REVIEW.md) for exact base/head provenance, path/rule/symbol multiplicity, coverage regressions, proof-policy limits, CI timing and manual follow-up. Read the [fixed-corpus census and per-file evidence](baselines/README.md); neither the inventory nor a candidate-proposed exemption is an approval.
