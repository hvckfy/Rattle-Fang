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
| `docs/PACKAGE_EXTENSIONS.md` | `/package-extensions/` |
| `docs/ERROR_HANDLING.md` | `/error-handling/` |
| `docs/FORM_INPUT.md` | `/form-input/` |
| `docs/ROUTE_GROUPS.md` | `/route-groups/` |
| `docs/ASYNC_HANDLERS.md` | `/async-handlers/` |
| `docs/HTTPS_EVALUATION.md` | `/https/` |
| `docs/HTTP2_EVALUATION.md` | `/http2/` |
| `docs/DESIGN.md` | `/design/` |
| `docs/STATUS.md` | `/status/` |
| `docs/GUARANTEES.md` | `/guarantees/` |
| `PLAN.md` | `/roadmap/` |
| `CONTRIBUTING.md` | `/contributing/` |
| `docs/benchmarks.md` (only when tracked) | `/benchmarks/` |
| `docs/BUILT_WITH_FANG.md` | `/built-with-fang/` |

Edit the canonical documents, never the staged output. `scripts/docs-manifest.mjs`
is the shared route map and sidebar definition used by the staging and checking scripts
and `astro.config.mjs`. `npm test` compares the table above with it.

During staging:

- Links resolve against the original repository path. Staged documents map to
  base-prefixed site routes with query and hash preserved; other repository files
  map to GitHub source URLs on `master`; relative images map to raw source URLs.
  Code blocks and code spans are left untouched. `scripts/links.mjs` finds the links
  with Sätteri, the Markdown parser that Astro renders the pages with.
- Figure markers become diagrams, and every top-level table gets a scrollable wrapper.
- Staging stops at a link that leads to no repository file, at text that looks like a
  link but is not one, such as a bare target with a space, and at link definitions and
  HTML links. Use inline Markdown links. `scripts/check-docs.py` in the repository root
  applies the same rules to all tracked Markdown, and both checkers run the cases in
  `scripts/doc-link-fixtures.json`.
- Frontmatter is generated: the H1 that starts a document becomes the page title, the first
  substantive paragraph becomes the description, and the edit link points at the
  canonical source file. The README renders as a splash landing page whose hero
  tagline is derived from its intro paragraph.
- The FANG-027 roadmap task item receives a stable HTML anchor so the Benchmarks
  nav entry can target it until `docs/benchmarks.md` is tracked; when that file
  exists, it is staged and linked instead. No benchmark output is fabricated.
- ```` ```rattle ```` fences are highlighted with the Rust grammar (Rattle's Rust
  dialect uses Rust syntax; Shiki ships no Rattle grammar). This is a display
  choice only.

The page title has the id `_top` on the site, not the heading anchor that GitHub gives it.
Staging points links to a title at `_top`. GitHub also counts the title when it numbers
repeated headings, and Astro does not. The page check therefore refuses a heading that
repeats the title of its page.

After the build, `scripts/check-dist.mjs` parses the page of each document in the table and
checks that:

- the title is the only `h1` and has the id `_top`, and every `id` is unique;
- each link to this site, including the sidebar, leads to one of these pages and to an
  existing `id`;
- the sidebar has every link that `scripts/docs-manifest.mjs` configures, in order; the
  landing page has no sidebar;
- the links in the prose match the targets that the canonical source resolves to;
- the page shows exactly its figures from `scripts/figures.mjs`, each with a link to the
  full-size image, and the diagram files of these pages are valid. Only these links can
  lead to an image file instead of a page;
- a root-relative `href` or `src` of any other element starts with the base path;
- the landing page has its getting started and documentation actions in the main block, and
  the benchmark page has a table in a scrollable wrapper.

It does not request external links, look for asset files other than the figures or check
other pages, such as the 404 page.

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
The scripts and tests use `github-slugger`, `satteri` and `@astrojs/markdown-satteri` from
that tree. They are not direct dependencies. The tree has several versions of the last two,
because Starlight requires older ones than Astro. `scripts/renderer.mjs` resolves them from
Astro, so the checks use the versions that render the pages. The heading and link fixtures
run without the plugins of Starlight. The checks after the build cover its complete output.

```sh
npm run build    # stage canonical docs, then astro build -> dist/
npm run dev      # stage canonical docs, then astro dev
npm run preview  # serve the built dist/
npm run stage    # regenerate Markdown and figures
npm test         # check the link, page and figure fixtures
```

Per project standards, all compilation and verification runs on approved remote
Linux CI only.
