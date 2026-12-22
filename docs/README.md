# Fang documentation

The bounded HTTP exchange, routing, middleware, and one-shot example are verified. The project is experimental, has no stable API or installable package, and is not production-ready. These documents describe what the repository contains and what work is Planned.

The [official documentation website](https://hvckfy.github.io/Rattle-Fang/) presents these repository documents. It does not maintain a separate copy of their Markdown.

## Index

| Document | Contents |
| --- | --- |
| [README](../README.md) | What Fang is and what this repository currently contains. |
| [Project plan](../PLAN.md) | MVP, framework feature-parity matrix, tasks, dependencies, and acceptance criteria. |
| [Status](STATUS.md) | Factual current state of the repository and planned work. |
| [Getting started](GETTING_STARTED.md) | Run the checkout-based health endpoint example in hosted CI. |
| [Benchmarks](benchmarks.md) | Loopback comparison with Gin and Axum: methodology, hosted reproduction, and verified results status. |
| [Manual batch diagnostics](../benchmarks/diagnostics.md) | Hosted diagnostic matrix and interpretation of batch and connection-lifecycle timing. |
| [Design direction](DESIGN.md) | Planned purpose, target qualities, feature areas, and non-goals. |
| [HTTP/2 and gRPC evaluation](HTTP2_EVALUATION.md) | Planned transport, stream ownership, resource limits and implementation gates. |
| [Optional HTTPS evaluation](HTTPS_EVALUATION.md) | TLS implementations, server adapter proposal, ownership and security gates. |
| [URL-encoded form input](FORM_INPUT.md) | Proposed, planned FANG-025 contract for bounded form-body decoding. |
| [Owned HTTP continuations](ASYNC_HANDLERS.md) | Experimental timer and readable-socket continuation contract and pinned runtime inventory. |
| [Protocol Buffers codec](../packages/fang-protobuf/README.md) | Independent bounded native scalar, nested and repeated wire codec; no gRPC transport. |
| [Optional profiler](../tools/fang-prof/README.md) | Linux process profiling and explicit application-stage counters. |
| [Project standards](../AGENTS.md) | Engineering, review, and CI standards. |
| [Contributor guide](../CONTRIBUTING.md) | Branch, commit, pull request, and merge workflow. |

## Adding documentation

Add pages only to document implemented behavior, defined plans, or project rules. Keep Planned work separate from current behavior. Use Tutorials, Guides, Concepts, and Reference when implemented features justify those categories. Link substantive new pages from this index and do not add placeholders.
