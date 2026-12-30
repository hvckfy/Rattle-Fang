// Build-time staging of canonical repository Markdown into Starlight content.
//
// The tracked repository documents are the single source of truth. This script
// runs before `astro dev` and `astro build` and writes generated pages into the
// Git-ignored `src/content/docs/` directory using the known route IDs from
// docs-manifest.mjs. For each source it:
//
// - uses the H1 that starts the document as the page title (Starlight renders the
//   title, so the Markdown H1 is removed) and points links to it at the title id
// - rewrites links resolved against the original repository path: staged
//   documents map to base-prefixed site routes with query/hash preserved, other
//   repository files map to GitHub source URLs on the default branch, and
//   relative images map to raw.githubusercontent.com; a link that links.mjs cannot
//   resolve stops the build
// - replaces figure markers with the diagrams of figures.mjs and gives every table a
//   scrollable wrapper
// - generates frontmatter: title, description, canonical edit URL, and a splash
//   hero derived from the README intro for the landing page
// - injects a stable anchor for the FANG-027 roadmap task item (a list item, not
//   a heading) so the Benchmarks nav entry works until docs/benchmarks.md exists
//
// Code blocks and code spans stay unchanged, except the fence language: ```rattle
// fences are highlighted with the Rust grammar: Rattle's Rust dialect uses Rust
// syntax, and Shiki has no Rattle grammar. This is a display choice only.

import { mkdir, rm, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  REPO_BRANCH,
  REPO_URL,
  ROADMAP_BENCHMARKS_ANCHOR,
  ROADMAP_BENCHMARKS_TASK,
  routeFor,
} from './docs-manifest.mjs';
import { readDocuments } from './documents.mjs';
import { stageFigures } from './figures.mjs';
import { rewriteLinks } from './links.mjs';
import { wrapTables } from './tables.mjs';

const siteDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = path.resolve(siteDir, '..');
const outDir = path.join(siteDir, 'src', 'content', 'docs');
const figureDir = path.join(siteDir, 'public', 'figures');

function toPlainText(markdown) {
  return markdown
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/[`*_~]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

/** First substantive paragraph as plain text, skipping headings, tables, and code. */
function firstParagraphText(body) {
  for (const block of body.split(/\n\s*\n/)) {
    const trimmed = block.trim();
    if (!trimmed || /^[#|>]/.test(trimmed) || trimmed.startsWith('```') || trimmed.startsWith('<')) {
      continue;
    }
    const plain = toPlainText(trimmed);
    if (plain.length >= 60) return plain;
  }
  return undefined;
}

function clamp(text, max) {
  if (text.length <= max) return text;
  const cut = text.slice(0, max - 1);
  const lastSpace = cut.lastIndexOf(' ');
  return `${cut.slice(0, lastSpace > 0 ? lastSpace : cut.length)}…`;
}

/** Landing hero tagline: the README intro's first sentence, without the leading name. */
function heroTagline(body) {
  const plain = firstParagraphText(body);
  if (!plain) return undefined;
  const sentence = plain.split(/(?<=\.)\s+/)[0];
  const tagline = sentence.replace(/^Fang is\s+/i, '');
  return tagline.charAt(0).toUpperCase() + tagline.slice(1);
}

/** Give the FANG-027 task list item a stable anchor without editing canonical docs. */
function injectRoadmapAnchor(body) {
  const lines = body.split('\n');
  const index = lines.findIndex((line) => line.includes(`**${ROADMAP_BENCHMARKS_TASK}:`));
  if (index === -1) {
    console.warn(`warning: PLAN.md: ${ROADMAP_BENCHMARKS_TASK} task item not found; Benchmarks nav anchor not injected`);
    return body;
  }
  lines[index] = lines[index].replace(
    /^(\s*-\s+(?:\[[ xX]\]\s+)?)/,
    `$1<a id="${ROADMAP_BENCHMARKS_ANCHOR}"></a> `,
  );
  return lines.join('\n');
}

function frontmatterFor(doc, title, description, tagline) {
  const lines = ['---', `title: ${JSON.stringify(title)}`];
  if (description) lines.push(`description: ${JSON.stringify(description)}`);
  lines.push(`editUrl: ${JSON.stringify(`${REPO_URL}/edit/${REPO_BRANCH}/${doc.source}`)}`);
  if (doc.splash) {
    lines.push('template: splash', 'hero:', `  title: ${JSON.stringify(title)}`);
    if (tagline) lines.push(`  tagline: ${JSON.stringify(tagline)}`);
    lines.push(
      '  image:',
      '    file: "../../assets/fang-hero.svg"',
      `    alt: ${JSON.stringify('Fang emblem: two stylized fangs on a deep green tile')}`,
      '  actions:',
      `    - text: ${JSON.stringify('Get started')}`,
      `      link: ${JSON.stringify(routeFor('getting-started'))}`,
      '      icon: right-arrow',
      '      variant: primary',
      '    - text: Browse docs',
      `      link: ${JSON.stringify(routeFor('docs/index'))}`,
      '      variant: secondary',
      `    - text: ${JSON.stringify('View on GitHub')}`,
      `      link: ${JSON.stringify(REPO_URL)}`,
      '      icon: external',
      '      variant: minimal',
    );
  }
  lines.push('---', '');
  return lines.join('\n');
}

async function main() {
  const staged = readDocuments(repoRoot);

  // The output directories are fully generated; wipe them so removed sources never linger.
  await rm(figureDir, { recursive: true, force: true });
  await rm(outDir, { recursive: true, force: true });

  for (const doc of staged.values()) {
    const source = doc.id === 'roadmap' ? injectRoadmapAnchor(doc.body) : doc.body;
    const { body: linked } = rewriteLinks(source, doc.source, { repoRoot, staged });
    // Figures add HTML links, which rewriteLinks refuses in canonical text, and read the
    // plain tables below their markers. So they come after the links and before the wrappers.
    const body = wrapTables(await stageFigures(doc.id, linked, figureDir));

    const paragraph = firstParagraphText(body);
    const description = paragraph ? clamp(paragraph, 200) : undefined;
    const tagline = doc.splash ? heroTagline(body) : undefined;
    const output = frontmatterFor(doc, doc.title, description, tagline) + body;

    const destination = path.join(outDir, `${doc.id}.md`);
    await mkdir(path.dirname(destination), { recursive: true });
    await writeFile(destination, output.endsWith('\n') ? output : `${output}\n`, 'utf8');
    console.log(`staged ${doc.source} -> src/content/docs/${doc.id}.md`);
  }

  console.log(`Staged ${staged.size} canonical documents into src/content/docs.`);
}

main().catch((error) => {
  console.error(error instanceof Error ? error.message : error);
  process.exitCode = 1;
});
