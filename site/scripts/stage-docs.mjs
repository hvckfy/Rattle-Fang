// Build-time staging of canonical repository Markdown into Starlight content.
//
// The tracked repository documents are the single source of truth. This script
// runs before `astro dev` and `astro build` and writes generated pages into the
// Git-ignored `src/content/docs/` directory using the known route IDs from
// docs-manifest.mjs. For each source it:
//
// - extracts the first H1 as the page title (Starlight renders the title, so the
//   Markdown H1 is removed to avoid duplication)
// - rewrites links resolved against the original repository path: staged
//   documents map to base-prefixed site routes with query/hash preserved, other
//   repository files map to GitHub source URLs on the default branch, and
//   relative images map to raw.githubusercontent.com
// - generates frontmatter: title, description, canonical edit URL, and a splash
//   hero derived from the README intro for the landing page
// - injects a stable anchor for the FANG-027 roadmap task item (a list item, not
//   a heading) so the Benchmarks nav entry works until docs/benchmarks.md exists
//
// Link rewriting skips fenced code blocks and inline code spans. ```rattle
// fences are highlighted with the Rust grammar: Rattle's Rust dialect uses Rust
// syntax, and Shiki has no Rattle grammar. This is a display choice only.

import { existsSync, statSync } from 'node:fs';
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises';
import { stageFigures } from './figures.mjs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  DOCS,
  RAW_REPO_URL,
  REPO_BRANCH,
  REPO_URL,
  ROADMAP_BENCHMARKS_ANCHOR,
  ROADMAP_BENCHMARKS_TASK,
  navAnchorTargets,
  routeFor,
  slugifyHeading,
} from './docs-manifest.mjs';

const siteDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = path.resolve(siteDir, '..');
const outDir = path.join(siteDir, 'src', 'content', 'docs');

const warnings = [];
const warn = (message) => warnings.push(message);

// Inline links/images: optional angle-bracket destination, balanced parentheses
// in bare destinations, optional quoted or parenthesized title.
const LINK_RE =
  /(!?)\[([^\]]*)\]\(\s*(?:<([^>]*)>|((?:[^()\s]|\([^()\s]*\))+))(?:\s+("[^"]*"|'[^']*'|\([^)]*\)))?\s*\)/g;
const CODE_SPAN_RE = /(`+)(.*?)\1/g;
const REF_DEF_RE = /^(\s*\[[^\]]+\]:\s*)(<[^>]*>|\S+)(.*)$/;
const FENCE_RE = /^ {0,3}(`{3,}|~{3,})(.*)$/;
const HEADING_RE = /^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$/;
const HTML_ANCHOR_RE = /<a\s+(?:id|name)="([^"]+)"/g;
const CODE_PLACEHOLDER_RE = /\u0000(\d+)\u0000/g;

const isExternal = (target) => /^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(target);

/** Rewrite one link destination relative to its original repository source path. */
function rewriteTarget(rawTarget, sourcePath, ctx, isImage) {
  let target = rawTarget.trim();
  if (target.startsWith('<') && target.endsWith('>')) target = target.slice(1, -1);
  if (!target || isExternal(target) || target.startsWith('#')) return target;

  const [, pathPart, suffix = ''] = target.match(/^([^?#]*)([?#].*)?$/);
  if (!pathPart) return target;

  let decoded = pathPart;
  try {
    decoded = decodeURIComponent(pathPart);
  } catch {
    // Keep the raw path when it is not valid percent-encoding.
  }
  const resolved = path.posix.normalize(path.posix.join(path.posix.dirname(sourcePath), decoded));
  if (resolved === '..' || resolved.startsWith('../')) {
    warn(`${sourcePath}: link target escapes the repository: ${rawTarget}`);
    return target;
  }

  const doc = ctx.staged.get(resolved);
  if (doc) {
    const hashIndex = suffix.indexOf('#');
    if (hashIndex !== -1) {
      ctx.anchorChecks.push({ id: doc.id, anchor: suffix.slice(hashIndex + 1), from: sourcePath });
    }
    return routeFor(doc.id) + suffix;
  }

  const segments = resolved.split('/').map(encodeURIComponent).join('/');
  if (isImage) return `${RAW_REPO_URL}/${REPO_BRANCH}/${segments}${suffix}`;
  let kind = resolved.endsWith('/') ? 'tree' : 'blob';
  const absolute = path.join(repoRoot, resolved);
  if (kind === 'blob' && existsSync(absolute) && statSync(absolute).isDirectory()) kind = 'tree';
  return `${REPO_URL}/${kind}/${REPO_BRANCH}/${segments}${suffix}`;
}

/** Rewrite links on one line, protecting inline code spans from modification. */
function rewriteLine(line, sourcePath, ctx) {
  const spans = [];
  let work = line.replace(CODE_SPAN_RE, (match) => {
    spans.push(match);
    return `\u0000${spans.length - 1}\u0000`;
  });
  work = work.replace(LINK_RE, (_match, bang, text, angleDest, bareDest, title) => {
    const rewritten = rewriteTarget(angleDest ?? bareDest, sourcePath, ctx, bang === '!');
    const dest = angleDest === undefined ? rewritten : `<${rewritten}>`;
    return `${bang}[${text}](${dest}${title ? ` ${title}` : ''})`;
  });
  work = work.replace(REF_DEF_RE, (_match, prefix, dest, rest) => {
    return prefix + rewriteTarget(dest, sourcePath, ctx, false) + rest;
  });
  return work.replace(CODE_PLACEHOLDER_RE, (_match, index) => spans[Number(index)]);
}

/** Rewrite links outside fenced code blocks; map ```rattle fences to the Rust grammar. */
function transformBody(text, sourcePath, ctx) {
  const out = [];
  let fence = null;
  const lines = text.split('\n');
  for (let i = 0; i < lines.length; i++) {
    let line = lines[i];
    const fenceMatch = line.match(FENCE_RE);
    if (fence) {
      if (
        fenceMatch &&
        fenceMatch[1][0] === fence.char &&
        fenceMatch[1].length >= fence.length &&
        fenceMatch[2].trim() === ''
      ) {
        fence = null;
      }
      out.push(line);
      continue;
    }
    if (fenceMatch) {
      const marker = fenceMatch[1];
      const info = fenceMatch[2].trim();
      if (marker[0] === '`' && info.split(/\s+/)[0] === 'rattle') {
        line = line.replace('rattle', 'rust');
      }
      fence = { char: marker[0], length: marker.length };
      out.push(line);
      continue;
    }
    // Blank lines keep the pipe table in Markdown mode inside the HTML wrapper.
    // Read the separator to avoid counting pipes in header labels or links.
    const divider = lines[i + 1] ?? '';
    if (line.startsWith('|') && /^\|(?:[ \t]*:?-+:?[ \t]*\|)+[ \t]*$/.test(divider)) {
      const wide = divider.split('|').length - 2 > 3;
      out.push(wide
        ? '<div class="table-region wide" tabindex="0" role="region" aria-label="Scrollable data table">'
        : '<div class="table-region compact">', '');
      while (i < lines.length && lines[i].startsWith('|')) {
        out.push(rewriteLine(lines[i++], sourcePath, ctx));
      }
      i--;
      out.push('', '</div>', '');
      continue;
    }
    out.push(rewriteLine(line, sourcePath, ctx));
  }
  return out.join('\n');
}

/** Heading slugs (GitHub-style, with duplicate counters) and explicit HTML anchors. */
function collectAnchors(text) {
  const anchors = new Set();
  const counts = new Map();
  let fence = null;
  for (const line of text.split('\n')) {
    const fenceMatch = line.match(FENCE_RE);
    if (fence) {
      if (
        fenceMatch &&
        fenceMatch[1][0] === fence.char &&
        fenceMatch[1].length >= fence.length &&
        fenceMatch[2].trim() === ''
      ) {
        fence = null;
      }
      continue;
    }
    if (fenceMatch) {
      fence = { char: fenceMatch[1][0], length: fenceMatch[1].length };
      continue;
    }
    const heading = line.match(HEADING_RE);
    if (heading) {
      const base = slugifyHeading(heading[2]);
      const seen = counts.get(base) ?? 0;
      counts.set(base, seen + 1);
      anchors.add(seen === 0 ? base : `${base}-${seen}`);
    }
    for (const match of line.matchAll(HTML_ANCHOR_RE)) anchors.add(match[1]);
  }
  return anchors;
}

/** Remove the first H1; Starlight renders the frontmatter title instead. */
function extractTitle(body, fallback) {
  const lines = body.split('\n');
  const index = lines.findIndex((line) => /^#\s+/.test(line));
  if (index === -1) return { title: fallback, body };
  const title = lines[index].replace(/^#\s+/, '').replace(/\s+#+\s*$/, '').trim();
  lines.splice(index, 1);
  if (lines[index] === '') lines.splice(index, 1);
  return { title: title || fallback, body: lines.join('\n').replace(/^\n+/, '') };
}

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
    warn(`PLAN.md: ${ROADMAP_BENCHMARKS_TASK} task item not found; Benchmarks nav anchor not injected`);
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
  const staged = new Map();
  for (const doc of DOCS) {
    if (!existsSync(path.join(repoRoot, doc.source))) {
      if (doc.optional) {
        console.log(`skip ${doc.source} (not tracked; /${doc.id}/ route omitted)`);
        continue;
      }
      throw new Error(`Canonical source missing: ${doc.source}`);
    }
    staged.set(doc.source, doc);
  }

  const ctx = { staged, anchorChecks: [] };
  const anchorsById = new Map();

  // The output directory is fully generated; wipe it so removed sources never linger.
  const figureDir = path.join(siteDir, 'public', 'figures');
  await rm(figureDir, { recursive: true, force: true });
  await rm(outDir, { recursive: true, force: true });

  for (const doc of staged.values()) {
    const raw = await readFile(path.join(repoRoot, doc.source), 'utf8');
    let { title, body } = extractTitle(raw, doc.fallbackTitle);
    if (doc.id === 'roadmap' && !collectAnchors(body).has(ROADMAP_BENCHMARKS_ANCHOR)) {
      body = injectRoadmapAnchor(body);
    }
    // Read the canonical table before adding its scrolling wrapper.
    body = await stageFigures(doc.id, body, figureDir);
    body = transformBody(body, doc.source, ctx);
    anchorsById.set(doc.id, collectAnchors(body));

    const paragraph = firstParagraphText(body);
    const description = paragraph ? clamp(paragraph, 200) : undefined;
    const tagline = doc.splash ? heroTagline(body) : undefined;
    const output = frontmatterFor(doc, title, description, tagline) + body;

    const destination = path.join(outDir, `${doc.id}.md`);
    await mkdir(path.dirname(destination), { recursive: true });
    await writeFile(destination, output.endsWith('\n') ? output : `${output}\n`, 'utf8');
    console.log(`staged ${doc.source} -> src/content/docs/${doc.id}.md`);
  }

  // Navigation anchors must exist; fail loudly when canonical headings drift.
  const benchmarksStaged = staged.has('docs/benchmarks.md');
  for (const { id, anchor } of navAnchorTargets(benchmarksStaged)) {
    if (!anchorsById.get(id)?.has(anchor)) {
      throw new Error(
        `Navigation anchor missing: ${id}#${anchor}. ` +
          'Update site/scripts/docs-manifest.mjs to match the canonical headings.',
      );
    }
  }
  // Anchors inside canonical prose are owned by the repository's own doc checker.
  for (const { id, anchor, from } of ctx.anchorChecks) {
    if (!anchorsById.get(id)?.has(anchor)) {
      warn(`${from}: rewritten link anchor not found in staged ${id}: #${anchor}`);
    }
  }

  for (const message of warnings) console.warn(`warning: ${message}`);
  console.log(`Staged ${staged.size} canonical documents into src/content/docs.`);
}

main().catch((error) => {
  console.error(error instanceof Error ? error.message : error);
  process.exitCode = 1;
});
