# Fang project standards

These rules apply to everyone and every tool working in this repository.

## 1. Project scope

- Fang is an experimental HTTP framework for Rattle with a verified bounded HTTP/1 implementation; performance claims require measured evidence. Take inspiration from Gin's simplicity and developer experience, not its internals.
- Production-quality open source is a goal, not a readiness claim. Implement the framework incrementally according to [PLAN.md](PLAN.md). The upstream Rattle toolchain baseline does not build Fang; Fang-specific checks must name their targets explicitly. Distinguish implemented and verified behavior from planned work. Do not imply that a supported or stable public API, examples, installable package, release, or production-ready deployment exists unless the roadmap verifies it.
- Follow explicit user requirements and verified repository facts. When instructions conflict or assumptions lack evidence, resolve them before proceeding. Use [PLAN.md](PLAN.md) as the canonical roadmap and [the docs index](docs/README.md) to find supporting documents.

## 2. Rattle

- Rattle is not Rust. Do not assume Rust APIs, idioms, tooling, or framework patterns apply.
- Before writing Rattle or relying on a language contract, read the [official Rattle guide](https://github.com/anthropics/rattle/blob/main/rattle/docs/GUIDE.md). Match the selected upstream revision and verify language, library, toolchain, and platform capabilities against upstream sources. Do not invent features or commands.

## 3. Engineering priorities

- Favor simplicity, correctness, readability, and maintainability. Make behavior explicit and prefer composition to special cases and speculative abstractions.
- Make the smallest complete change that meets the requirement.

### Dependencies

- Verify new dependencies against the selected Rattle compiler, libraries, and upstream documentation. Assess necessity, maintenance, licensing, known vulnerabilities, and performance impact.
- Prefer reliable existing implementations where suitable. Keep the dependency set minimal, justify each addition, pin versions where supported for reproducibility, and honor third-party licenses.

## 4. Code quality

- Apply the [Fang coding and review conventions](docs/CODE_STYLE.md). Review unsupported lexical contexts manually and distinguish compiler or proof evidence from style checks. For applicable PRs, inspect the [trusted lint report](tools/rattle-lint/ci/REVIEW.md) for the exact current pair; do not approve your own new exemptions or mistake `manual_review_required` for a clean result.

- Write code, names, and comments in English. Use clear names, direct control flow, focused modules, and explicit error handling.
- Remove unused, dead, and placeholder code. Use named constants for non-obvious values. Avoid global mutable state and unnecessary wrappers. Do not impose arbitrary file or function length limits.
- Comment to explain non-obvious intent, invariants, or constraints, not to restate code. Omit decorative, AI-generated, personal, or history comments.

## 5. Architecture

- Keep responsibilities cohesive, boundaries clear, and dependencies deliberate. Avoid unnecessary coupling and dependency cycles.
- Grow the architecture incrementally around real behavior. Do not create empty or speculative modules.

## 6. Public API

- Keep the public surface small and idiomatic for the verified Rattle version. Make common operations concise, name them consistently, and prefer composable operations with sensible, explicit defaults.
- Document API guarantees, limits, ownership, lifecycle, concurrency, errors, and compatibility. Distinguish guarantees from internal choices. Do not break compatibility silently, promise stability before the plan allows it, or expose internals solely for tests.

## 7. Performance

- Prioritize correctness. Minimize unnecessary allocations, copies, synchronization, and blocking. Profile and benchmark before adding complex optimizations.
- Follow the [benchmark policy](docs/benchmarks.md#when-to-run-benchmarks) to decide when a change needs a benchmark. Use reproducible benchmarks for performance changes and investigate measurable regressions. Support performance, production, and platform claims with evidence. Document safety invariants, assumptions, and guarantees for any unsafe code.
- Keep rare and optional work out of the [ordinary request path](docs/CODE_STYLE.md#the-ordinary-request-path). The compiler can inline it there without a visible change in the source. When the [budget check](tools/hot-path/README.md) fails, follow [the procedure](docs/CODE_STYLE.md#when-the-budget-check-fails). Do not raise the budget only to make the check pass.

## 8. Security

- Treat all HTTP input as untrusted. Account for malformed and oversized requests, resource exhaustion and leaks, path traversal, header injection, serialization risks, information disclosure, concurrency hazards, timeouts, and cancellation.
- Use secure defaults where supported. Do not expose sensitive internal details in default client-facing errors. Document actual limits, known issues, and unsupported protections. Do not assume upstream verification or language guarantees make Fang safe to deploy.

## 9. Testing

- For changed behavior, test success, invalid input, boundaries, and failure as applicable. Add meaningful unit, integration, regression, public API, and documentation-example tests, and benchmarks where relevant.
- Test observable behavior rather than internals. Keep tests deterministic. Do not weaken, disable, or suppress checks to make changes pass.

## 10. Documentation

- Write concise, active, technically accurate English. Omit marketing, emojis, filler, dates, authorship, conversation, chronology, decision logs, and AI logs.
- Lead guides with the reader's task. Use short sections with descriptive headings, preserve linked anchors and put limits beside the example they constrain. Keep canonical Markdown useful on GitHub and GitHub Pages.
- Keep exact measurements in tables. State the workload, units, revision, run and limits of each comparison. Generate chart values from those tables during site staging. Give informative diagrams alternative text and a nearby explanation. Follow the [site figure guide](site/README.md#figures-on-github-pages).
- Use the present tense for implemented behavior. Label unrealized work as Planned and keep it separate in the plan, status, or design documents.
- Describe real behavior, limitations, and errors. Use exact-case relative links for internal references, and exercise realistic executable examples in CI.
- Every PR must review affected Markdown and update it in the same PR when behavior, public API, configuration, installation, dependencies, limits, verification or release status changes. Review root `README.md` for capability/API/configuration/installation changes, and the documentation index, status, design, plan, benchmark and optional-package documentation as applicable. Distinguish published tags from unreleased default-branch changes, and link exact verification evidence rather than treating plans or pending PRs as current behavior. Add a [changelog](CHANGELOG.md) entry for each user-visible change, as the [versioning policy](docs/VERSIONING.md#changelog) defines.
- Never name a branch in documentation, link to one, or cite a commit that only a branch contains. These references stop working when the branch is deleted. Cite a commit of `master` or of a pull request, a release tag, an issue comment or a workflow run, as [Cite durable evidence](CONTRIBUTING.md#cite-durable-evidence) describes.
- The PR description must list the documentation reviewed and changed, or give a concrete reason why the change has no documentation impact. Reviewers check factual claims against the implementation and verified evidence, and request changes before merge when documentation is stale or incomplete. Do not edit unrelated files just to satisfy this rule.

## 11. Repository documentation structure

- Keep canonical documentation in the repository without a private knowledge base dependency. Use [README](README.md) for the current project overview, [PLAN.md](PLAN.md) for the roadmap, [CONTRIBUTING.md](CONTRIBUTING.md) for contributor workflow, and [docs/](docs/README.md) for user documentation. Keep project standards here and `CLAUDE.md` as a pointer to this file.
- Research mature frameworks and upstream Rattle and Anthropic repositories. Use their conventions as references, not templates or evidence of equivalent Rattle tooling.
- Use Tutorials, Guides, Concepts, and Reference categories only when implemented material justifies them. Add examples only when they are executable. Do not create empty pages or directories or document nonexistent usage, APIs, or installation.
- Keep tracked files, scripts, workflows, and documentation purposeful. Remove obsolete or redundant code and artifacts; avoid duplicate documentation and unnecessary development infrastructure. Keep the roadmap actionable and separate unrelated cleanup from a scoped contribution.
- Use `SECURITY.md` for vulnerability reporting and supported release policy once a disclosure channel and release policy are verified. Keep the [changelog](CHANGELOG.md) to the user-visible changes of each version. Defer a code of conduct until justified. Add a license only with owner approval.

## 12. CI and platform

- Perform all compilation, testing, formatting, linting, benchmarking, automated documentation validation, packaging, and release work on approved remote Linux CI runners only.
- On a Mac, only edit, inspect, or perform Git operations. Do not use macOS CI runners, hosted or self-hosted.
- Use standard GitHub-hosted `ubuntu-24.04` for documentation CI and the initial Rattle baseline. Pin the upstream revision and the action that installs the prebuilt compiler. Verify the pinned archive and compiler SHA-256 checksums during installation. Before adding Fang source or Fang build configuration, compile and run the upstream smoke program, verify its output in remote CI, and merge the [Phase 1 baseline](PLAN.md#phase-1-remote-linux-ci-baseline). Source bootstrap is not required. Pin versions where supported, make workflows reproducible, minimize permissions, and protect secrets.
- For pull-request updates, use the classifier from the PR base commit. Reuse an implementation check only for an exact earlier head of the same PR, with unchanged check inputs and a successful named hosted job in the latest attempt of its completed PR workflow. A green workflow or skipped job alone is insufficient. Run documentation and site checks on the new head. Treat executable examples, archive contents, proofs, dependencies, toolchain pins, build files, and workflows as verification inputs. A merge or rewrite, ambiguous history, or unavailable evidence must not suppress a required check. Never disable proofs or claim skipped checks passed.
- Do not bypass failures. Report which checks ran and their actual remote results. Disclose unavailable or unrun checks without claiming success.

## 13. Workflow and review

- Before editing or delegating, [claim a task](CONTRIBUTING.md#claim-a-task). Search issues and PRs for overlapping work, including work under the same account. If the task is taken, coordinate or pick another unclaimed task within scope. Reuse the parent issue for subtasks. Link it in the PR and verify its status after merge.
- Inspect project instructions, relevant files, and checks. Verify upstream Rattle assumptions before relying on them.
- Ask before major architecture changes, new dependencies, scope expansion, or license changes. Implement only the agreed scope and assess how it affects architecture and the public API.
- Follow the [contribution workflow](CONTRIBUTING.md). Review the complete diff for correctness, architecture, public API, errors, resource ownership, concurrency, security, test quality, documentation, dependencies, and performance.
- After each successful merge, follow the [branch and worktree cleanup procedure](CONTRIBUTING.md#submit-and-merge). Verify the intended changes on the default branch and account for squash or rebase merges before removing task branches or clean worktrees. Preserve uncommitted, unique, user-created, and active dependent work.
- Address technical debt only when it materially affects quality. Record significant follow-up work as actionable tasks in [PLAN.md](PLAN.md). Do not mix unrelated refactoring into the change.

## 14. Definition of done

- All acceptance criteria are met, the agreed scope is implemented, appropriate tests and docs are in place, required remote Linux CI checks pass, and the roadmap reflects verified status. The diff contains no unrelated artifacts.
- Disclose known limitations and missing verification. A contribution is Done only after merge.
