# Fang documentation site

Static Astro + Starlight site for the official Fang documentation. The repository's
`docs-site` workflow builds it on GitHub-hosted `ubuntu-24.04` and publishes successful
`master` builds to GitHub Pages at `https://hvckfy.github.io/Rattle-Fang/`.

The site presents the current default branch; it is not a frozen copy of the published v0.1.0 source release. Optional package and evaluation documents are linked from the canonical documentation index.

## Single source of truth

The site keeps no hand-maintained copy of the documentation. `scripts/stage-docs.mjs`
stages the canonical repository Markdown into the Git-ignored `src/content/docs/`
directory before every dev/build run, using known route IDs:

| Canonical source | Route (under `/Rattle-Fang`) |
| --- | --- |
| `README.md` | `/` (splash landing page) |
| `docs/README.md` | `/docs/` |
| `docs/GETTING_STARTED.md` | `/getting-started/` |
| `docs/DESIGN.md` | `/design/` |
| `docs/STATUS.md` | `/status/` |
| `PLAN.md` | `/roadmap/` |
| `CONTRIBUTING.md` | `/contributing/` |
| `docs/benchmarks.md` (only when tracked) | `/benchmarks/` |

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
and responsive layout are Starlight built-ins. The Fang identity is a restrained
CSS palette override plus the SVG mark in `src/assets/` and `public/favicon.svg`.

## Build

Requires Node `24.24.0` (see `.nvmrc`). Direct dependencies are pinned exactly:
`astro@7.5.2` and `@astrojs/starlight@0.43.3`. `package-lock.json` is committed;
the hosted workflow installs exactly its locked dependency tree with `npm ci`.

```sh
npm run build    # stage canonical docs, then astro build -> dist/
npm run dev      # stage canonical docs, then astro dev
npm run preview  # serve the built dist/
npm run stage    # only regenerate src/content/docs/
```

Per project standards, all compilation and verification runs on approved remote
Linux CI only.
