# Fang documentation site

Static Astro + Starlight site for the official Fang documentation. The repository's
`docs-site` workflow builds it on GitHub-hosted `ubuntu-24.04` and publishes successful
`master` builds to GitHub Pages at `https://hvckfy.github.io/Rattle-Fang/`.

The site follows `master`. Use the documentation at a release tag for that version.

## Single source of truth

The site keeps no hand-maintained copy of the documentation. `scripts/stage-docs.mjs`
stages the canonical repository Markdown into the Git-ignored `src/content/docs/`
directory before every dev/build run, using known route IDs:

| Canonical source | Route (under `/Rattle-Fang`) |
| --- | --- |
| `README.md` | `/` (splash landing page) |
| `docs/README.md` | `/docs/` |
| `docs/GETTING_STARTED.md` | `/getting-started/` |
| `docs/ERROR_HANDLING.md` | `/error-handling/` |
| `docs/FORM_INPUT.md` | `/form-input/` |
| `docs/ROUTE_GROUPS.md` | `/route-groups/` |
| `docs/ASYNC_HANDLERS.md` | `/async-handlers/` |
| `docs/HTTPS_EVALUATION.md` | `/https/` |
| `docs/HTTP2_EVALUATION.md` | `/http2/` |
| `docs/GUARANTEES.md` | `/guarantees/` |
| `docs/DESIGN.md` | `/design/` |
| `docs/STATUS.md` | `/status/` |
| `PLAN.md` | `/roadmap/` |
| `CONTRIBUTING.md` | `/contributing/` |
| `docs/benchmarks.md` (only when tracked) | `/benchmarks/` |
| `docs/BUILT_WITH_FANG.md` | `/built-with-fang/` |

Edit the canonical documents, never the staged output. `scripts/docs-manifest.mjs`
is the shared route map and sidebar definition used by both the staging script and
`astro.config.mjs`.

During staging:

- Links resolve against the original repository path. Staged documents map to
  base-prefixed site routes with query and hash preserved; other repository files
  map to GitHub source URLs on `master`; relative images map to raw source URLs.
  Fenced code blocks and inline code spans are left untouched.
- Frontmatter is generated: the first H1 becomes the page title, the first
  substantive paragraph becomes the description, and the edit link points at the
  canonical source file. The README renders as a splash landing page whose hero
  tagline is derived from its intro paragraph.
- The FANG-027 roadmap task item receives a stable HTML anchor so the Benchmarks
  nav entry can target it until `docs/benchmarks.md` is tracked; when that file
  exists, it is staged and linked instead. No benchmark output is fabricated.
- ```` ```rattle ```` fences are highlighted with the Rust grammar (Rattle's Rust
  dialect uses Rust syntax; Shiki ships no Rattle grammar). This is a display
  choice only.
- Navigation section anchors are validated against the staged headings; a missing
  nav anchor fails the build so drift is caught instead of silently broken.

Search (Pagefind), light/dark/auto themes, syntax highlighting with copy buttons,
and responsive layout are Starlight built-ins. `src/styles/custom.css` controls reading width, table scrolling,
figure sizing and theme colors.

## Figures on GitHub Pages

Keep the explanation and the full data in Markdown. Put a marker such as
`<!-- figure: routine -->` on its own line with a blank line on each side,
directly above the table. Use plain numeric cells and a single header row.
Register the page, alternative text and renderer in `scripts/figures.mjs`.
Read values from the adjacent table. Label units and series, and give each
metric a separate scale that starts at zero.

For a process diagram, use `flow` and keep the steps in sync with the adjacent
guide. Check that the labels fit at the intended width. Staging writes standalone
SVGs to `public/figures/` and embeds them with full-size links. The hosted build
checks markers, chart inputs and the rendered image paths. Generated files stay
out of Git. The website workflow retains the `docs-figures` artifact for seven
days on pull requests so reviewers can inspect the images before publication.

## Build

Requires Node `24.24.0` (see `.nvmrc`). Direct dependencies are pinned exactly:
`astro@7.5.2` and `@astrojs/starlight@0.43.3`. `package-lock.json` is committed;
the hosted workflow installs exactly its locked dependency tree with `npm ci`.

```sh
npm run build    # stage canonical docs, then astro build -> dist/
npm run dev      # stage canonical docs, then astro dev
npm run preview  # serve the built dist/
npm run stage    # regenerate Markdown and figures
```

Per project standards, all compilation and verification runs on approved remote
Linux CI only.
