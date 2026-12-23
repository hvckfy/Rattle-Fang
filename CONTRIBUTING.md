# Contributing to Fang

Follow the [project standards](AGENTS.md). Write code and documentation in English. The [project plan](PLAN.md) sets priorities and acceptance criteria.

## Claim a task

Use this process for every contribution, including documentation and CI changes.

1. Search [open issues](https://github.com/hvckfy/Rattle-Fang/issues) and [open pull requests](https://github.com/hvckfy/Rattle-Fang/pulls) by feature and roadmap ID. Check assignees, recent comments and draft PRs. If someone is working on the same change, coordinate there before starting another implementation.
2. Reuse an existing issue or [open a work item](https://github.com/hvckfy/Rattle-Fang/issues/new?template=work-item.md). Describe one deliverable, its acceptance criteria and the relevant `FANG-xxx` ID if one exists. For example, request IDs and CORS can have separate issues under FANG-022. Keep fixes to an existing PR on its issue. Never post vulnerability details or secrets in a public issue.
3. Before implementation starts, make sure the issue is assigned to the contributor who will do the work. If you have assignment rights, assign yourself. Otherwise, comment with your scope and request assignment to your account, then wait for the maintainer to assign you. A request alone does not authorize implementation. If someone else is assigned, coordinate before proceeding.
4. Link a draft PR early for longer tasks. If you pause or hand off work, leave a progress note and link the branch or PR. If you stop, remove your assignment or comment that the task is available again.

The [documentation workflow](.github/workflows/docs.yml) runs on pull requests and pushes to `master` using GitHub-hosted `ubuntu-24.04`. Use single-line inline links to exact-case tracked file paths. Enclose destinations containing spaces in angle brackets. Destinations can contain balanced parentheses and take an optional quoted or parenthesized title. For fragment targets, use plain ATX headings with or without closing `#` markers.

The checker skips links and headings inside backtick and tilde fences at the top level, in explicitly marked blockquotes, and in a single list item with space-indented continuation lines. It also checks final newlines and trailing whitespace. It does not fetch external links, parse all Markdown syntax, or run the Rattle toolchain.

The [documentation website workflow](.github/workflows/docs-site.yml) builds the Astro/Starlight site on pull requests and publishes successful builds from `master` to GitHub Pages. The site stages the Markdown sources already tracked in this repository; edit those source documents instead of maintaining a second copy under `site/`. Website dependencies are pinned separately from the Rattle toolchain.

On a new PR head, the base-version classifier selects only checks affected by the complete merge-base diff; a docs-only head does not run unrelated code checks. On a linear update, it starts at the event's previous head and looks back at most eight first-parent commits. It compares each candidate directly with the new head. To skip a previously applicable job it requires a unique successful PR workflow run for the candidate, the same PR, repositories, refs and base SHA, and a successful named hosted job in the current attempt. An intermediate skipped job is not evidence; the search may continue to an earlier head. The classification log identifies the reused SHA, run ID and attempt. Missing or conflicting evidence runs applicable jobs instead. Merges, rewritten history, and changes to workflows or classifier policy require fresh checks.

The consumer runs when the root README's single executable Rattle sample changes or cannot be identified. Fang source, proofs, root build inputs and unknown paths trigger exchange and consumer checks. Root tests trigger exchange; consumer tests trigger consumer. Documentation and website checks still run, and the archive is rebuilt and verified for each PR head.

The benchmark workload runs on a pull request only when the [benchmark policy](docs/benchmarks.md#when-to-run-benchmarks) selects its paths or the PR has the `benchmark` label. The author decides whether the label is needed and states the reason in the PR description; the reviewer checks that decision.

A newer push cancels unfinished Rattle, benchmark and archive runs of the same PR. A cancelled run is never reuse evidence.

The [proof cache workflow](.github/workflows/proof-cache.yml) checks the pinned Rattle standard library proofs on `master` and saves the results, keyed by the Rattle commit and Bazel version. Pull request jobs restore that cache but never save one. It contains no Fang results, so each job that runs still checks Fang's own proofs and executes its tests. If the cache is missing, for example after a toolchain update, the job checks the standard library itself and takes about eight minutes longer. Pushes to `master`, tags and manual runs do not restore the cache, so a release always gets a complete proof check.

## Prepare a change

1. Confirm the scope, dependencies and acceptance criteria on the claimed issue. Use the roadmap ID or issue number as the task ID.
2. Create a task branch named `<type>/<task-id>-<description>`. Use `feat`, `fix`, `refactor`, `docs`, `test`, `ci`, `perf`, or `chore` as the type and a short, hyphenated description.
3. Keep the change coherent and preserve unrelated work. Review affected Markdown and update tests, documentation and roadmap entries in the same PR. Changes to capability, public API, configuration or installation must review the root README; review the docs index, status, design, plan, benchmarks and relevant package README as applicable. Distinguish published release behavior from unreleased default-branch features. Leave unfinished tasks unchecked. If no documentation changes are warranted, explain the concrete reason in the PR rather than making blanket edits.
4. Update the [guarantee and evidence matrix](docs/GUARANTEES.md) in the same contribution when a production contract, supported subset, verification scope or trusted assumption changes. Name the production helper, exact checked contract or test, SHA, target and hosted run/attempt; distinguish functional proofs, safety/typing checks, finite tests and foreign assumptions. If the proposed property cannot be stated or verified, record the gap instead of claiming a proof. Include independent package/tool scope and proof-specific negative tests where applicable.
5. Review the complete diff against the project standards. Exclude secrets, temporary files, unrelated edits, and generated artifacts.

## Submit and merge

1. Commit using [Conventional Commits](https://www.conventionalcommits.org/), such as `docs: clarify the CI baseline`. Push the task branch and open a pull request.
2. Link the issue in the PR description. Use `Closes #123` when merging into `master` completes the issue. Use `Refs #123` for partial work and record what remains on the issue. Include the roadmap ID when applicable. Explain the change and report applicable tests and checks with actual results or reasons they did not run. Run required checks only on approved remote Linux CI.
3. Reviewers verify the documentation-impact statement against the actual change and check claims, limits, links, examples and verification evidence. Request changes when affected Markdown is missing or stale. Merge only after acceptance criteria, required review, and applicable CI checks are satisfied. Never bypass branch protections or force-push shared history. Do not perform other destructive history operations without approval.
4. After each successful merge, verify that the intended changes are present on the default branch. For squash or rebase merges, compare the integrated content or patch rather than relying on commit ancestry.
5. Confirm the task branch has no unique unfinished work and no active dependent branch. Remove the completed local and remote task branches and their clean worktrees, prune stale Git references and worktree registrations, and fast-forward the local default branch. Preserve uncommitted, unique, user-created, and active work; never force cleanup or discard work that has not been verified.

## Reproduce the source release

The [v0.1.0 release](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.1.0) is published and independently reproduced; [status](docs/STATUS.md#release-and-installation) links the exact runs. The [source release workflow](.github/workflows/release.yml) packages tracked source at a single commit, including the [Apache License 2.0](LICENSE), not a compiler, executable, or registry module. The two assets for a canonical `X.Y.Z` release are `fang-vX.Y.Z.tar.gz` and `SHA256SUMS`, distinct from GitHub's automatic source downloads. The generalized workflow requires the tag `vX.Y.Z` to match the one canonical version in the root `MODULE.bazel`; later release milestones are [issue-gated](PLAN.md#release-milestones) and not yet published. Tag protection must apply to the actual new tag. Never recreate the immutable `v0.1.0` tag.

1. **Before tagging:** every pull request runs `package` and `reproduce` on separate GitHub-hosted `ubuntu-24.04` runners against the PR head commit. The archive includes tracked documentation and commit metadata, so even a prose-only change needs a new archive. Both jobs use the [packaging script](scripts/package-source.sh): `git archive` uses commit metadata with a fixed prefix and tar mode mask, then `gzip -n -6` omits compressor timestamp and filename. `sha256sum` records the archive digest and basename; the workflow summary records Git, gzip, tar and SHA-256 tool versions.
2. **Publish a future version:** after meeting the milestone requirements, verified authorization, review and applicable checks, verify an active repository rule restricts creation of the target tag to an authorized publisher and prevents updates or deletion, including bypasses. The maintainer pushes a new lightweight tag pointing directly to the reviewed master commit, whose module version matches that tag. Do not move or recreate tags. The push rebuilds and compares both files and tests the extracted candidate before a separate release job creates the GitHub release. Only that job can write; it neither checks out source nor executes the archive.
3. **Reproduce after publication:** request a read-only run with `gh workflow run release.yml --repo hvckfy/Rattle-Fang --ref v0.1.0`. Use the intended published tag instead when reproducing a later release. This dispatches remote hosted verification only. Require `package` and `reproduce` to pass and `publish` to be skipped. The reproduction job compares both regenerated files byte for byte with the published assets and records the archive SHA-256. Do not build, package, or validate locally.

## Release readiness

Before tagging a release, verify each item against the exact commit being released and record the evidence in its release pull request:

- [ ] Rebuild the source archive and checksum from the tag on GitHub-hosted Linux; verify the separate reproduction run matches both published assets byte for byte.
- [ ] Confirm that `MODULE.bazel` declares the version that the tag names without its `v`, and that the change since the previous release follows the [versioning policy](docs/VERSIONING.md). Record the exact Rattle revision and Bazel version in the release pull request.
- [ ] Review the README, getting-started guide, design/API reference, status, and documentation website for claims that match the verified implementation; identify the API as unstable until the roadmap permits a stability claim.
- [ ] List supported behavior, concrete limits, and known gaps for request framing, connection reuse, concurrency, shutdown, security boundaries, and unsupported transports. Do not imply production readiness, unsupported HTTP/2, reusable HTTPS, WSS, or arbitrary asynchronous I/O. Distinguish the separately verified buffered HTTPS pilot and optional outbound TLS from core behavior.
- [ ] Confirm interoperability with the tested independent HTTP client and exact HTTP/1 request/response cases; state untested clients and protocols as limitations.
- [ ] Require the named proof-enabled root, exchange, consumer, documentation, package, and extracted-archive checks to pass on the release commit.
- [ ] Build and run every example presented as verified documentation using the hosted consumer or example checks; remove or clearly label any example that cannot be executed.
- [ ] If performance results are published, link the exact benchmark run and artifacts and retain the workload, runner configuration, repeated measurements, variance, and limitations. Do not use shared-runner performance as an unverified release gate.
- [ ] Verify the repository's required tag-protection rule and authorized publisher before enabling release publication.

The checks run from the extracted archive: documentation fixtures and links, protocol and loopback exchange tests, the separate consumer build, routing and middleware checks, and the health example. See the [toolchain pins and proof settings](docs/STATUS.md#rattle-baseline). A matching archive alone does not establish that these checks passed.

Publication requires the tag protection described above; workflow checks alone cannot close a race between checking a tag and creating a release. [GitHub CLI creates a draft, uploads assets, then publishes](https://cli.github.com/manual/gh_release_create); these steps are not atomic. The workflow refuses any existing release or draft and never edits, deletes, or overwrites release assets.

If publication fails, do not immediately rerun the tag workflow. Inspect the event commit, protected tag target, run logs, and release state, including drafts. A draft is not published: an authorized maintainer may publish it through GitHub only after confirming that it is for the intended protected version tag, both assets exactly match the successful `package`/`reproduce` artifact for the tagged commit, and the tag still points to that commit. If the draft is incomplete or cannot be verified, leave it unpublished and stop; do not delete it or move/recreate the tag as an automated retry. A published release must be checked with the documented manual reproduction workflow, not by rerunning the tag push.
