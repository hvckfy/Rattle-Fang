# Fang documentation site

Static Astro + Starlight site for the official Fang documentation. The repository's
`docs-site` workflow builds it on GitHub-hosted `ubuntu-24.04` and publishes successful
`master` builds to GitHub Pages at `https://hvckfy.github.io/Rattle-Fang/`.

The site presents the current default branch; it is not a frozen copy of a published source release. Optional package and evaluation documents are linked from the canonical documentation index.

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
| `docs/GUARANTEES.md` | `/guarantees/` |
| `PLAN.md` | `/roadmap/` |
| `CONTRIBUTING.md` | `/contributing/` |
| `docs/benchmarks.md` (only when tracked) | `/benchmarks/` |

Edit the canonical documents, never the staged output. `scripts/docs-manifest.mjs`
is the shared route map and sidebar definition used by the staging and checking scripts
and `astro.config.mjs`. `npm test` compares the table above with it.

During staging:

- Links resolve against the original repository path. Staged documents map to
  base-prefixed site routes with query and hash preserved; other repository files
  map to GitHub source URLs on `master`; relative images map to raw source URLs.
  Code blocks and code spans are left untouched. `scripts/links.mjs` finds the links
  with Sätteri, the Markdown parser that Astro renders the pages with.
- Staging stops at a link that leads to no repository file, at text that looks like a
  link but is not one, such as a bare target with a space, and at link definitions and
  HTML links. Use inline Markdown links. `scripts/check-docs.py` in the repository root
  applies the same rules to all tracked Markdown, and both checkers run the cases in
  `scripts/doc-link-fixtures.json`.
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

After the build, `scripts/check-dist.mjs` parses the rendered pages. Every site link,
including the sidebar, must lead to a rendered page and to an existing `id`; an `id`
must be unique; assets must stay under the base path. The links in the prose of each
page must match the targets that its canonical source resolves to. The landing page must
have its getting started action in the main block. The anchors are the ids that Astro
generates, so the page title has the id `_top` instead of a heading anchor.

Search (Pagefind), light/dark/auto themes, syntax highlighting with copy buttons,
and responsive layout are Starlight built-ins. The Fang identity is a restrained
CSS palette override plus the SVG mark in `src/assets/` and `public/favicon.svg`.

## Build

Requires Node `24.24.0` (see `.nvmrc`). Direct dependencies are pinned exactly:
`astro@7.5.2` and `@astrojs/starlight@0.43.3`. `package-lock.json` is committed;
the hosted workflow installs exactly its locked dependency tree with `npm ci`.
The scripts and tests import `satteri` and `@astrojs/markdown-satteri` from that tree,
where Starlight already requires them. They are not direct dependencies.

```sh
npm run build    # stage canonical docs, then astro build -> dist/
npm run dev      # stage canonical docs, then astro dev
npm run preview  # serve the built dist/
npm run stage    # only regenerate src/content/docs/
npm test         # check the link, anchor and page fixtures
```

Per project standards, all compilation and verification runs on approved remote
Linux CI only.
