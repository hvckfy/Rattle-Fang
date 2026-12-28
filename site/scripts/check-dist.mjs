import { existsSync, readFileSync } from 'node:fs';
import { figures } from './figures.mjs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  DOCS,
  SITE_BASE,
  navAnchorTargets,
} from './docs-manifest.mjs';

const siteDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = path.resolve(siteDir, '..');
const distDir = path.join(siteDir, 'dist');
const failures = [];

function fail(message) {
  failures.push(message);
}

function routePath(id) {
  if (id === 'index') return '/';
  if (id.endsWith('/index')) return `/${id.slice(0, -'/index'.length)}/`;
  return `/${id}/`;
}

function outputPath(id) {
  const route = routePath(id).replace(/^\/|\/$/g, '');
  return path.join(distDir, route, 'index.html');
}

const staged = DOCS.filter((doc) => existsSync(path.join(repoRoot, doc.source)));
const pages = new Map();
for (const doc of staged) {
  const file = outputPath(doc.id);
  if (!existsSync(file)) {
    fail(`Missing rendered route for ${doc.source}: ${path.relative(distDir, file)}`);
    continue;
  }
  const html = readFileSync(file, 'utf8');
  pages.set(doc.id, html);
  if (!/<h1\b/i.test(html)) fail(`${doc.source}: rendered page has no primary heading`);

  for (const match of html.matchAll(/\b(?:href|src)="(\/[^"]*)"/g)) {
    const target = match[1];
    if (target.startsWith('//')) continue;
    if (target !== SITE_BASE && !target.startsWith(`${SITE_BASE}/`)) {
      fail(`${doc.source}: unbased internal asset or link: ${target}`);
    }
  }
}

for (const { id, anchor } of navAnchorTargets(staged.some((doc) => doc.id === 'benchmarks'))) {
  const html = pages.get(id);
  if (html && !html.includes(`id="${anchor}"`)) {
    fail(`Rendered navigation anchor is missing: ${id}#${anchor}`);
  }
}

for (const [name, { page }] of figures) {
  if (!pages.has(page)) continue;
  const url = `${SITE_BASE}/figures/${name}.svg`;
  const html = pages.get(page);
  if (!html.includes(`src="${url}"`) || !html.includes(`href="${url}"`)) {
    fail(`${page}: missing embedded image or full-size link for ${url}`);
  }
  const file = path.join(distDir, 'figures', `${name}.svg`);
  const svg = existsSync(file) ? readFileSync(file, 'utf8') : '';
  if (!svg.startsWith('<svg ') || !svg.includes('<title>') || /NaN|Infinity|undefined/.test(svg)) {
    fail(`Missing or invalid diagram: ${url}`);
  }
}

const benchmarks = pages.get('benchmarks');
if (benchmarks && !/class="table-region wide"[^>]*>\s*<table\b/.test(benchmarks)) {
  fail('Benchmark tables are missing their scrollable regions');
}

const landing = pages.get('index');
if (landing) {
  for (const route of ['/getting-started/', '/docs/', '/roadmap/']) {
    const target = `${SITE_BASE}${route}`;
    if (!landing.includes(target)) fail(`Landing page is missing its ${target} action/link`);
  }
}

const searchBundle = path.join(distDir, 'pagefind', 'pagefind.js');
if (!existsSync(searchBundle)) fail('Starlight Pagefind search bundle was not generated');

if (failures.length > 0) {
  console.error(failures.map((failure) => `FAIL: ${failure}`).join('\n'));
  process.exitCode = 1;
} else {
  console.log(`Verified ${pages.size} rendered routes, navigation anchors, base-prefixed links, and Pagefind output.`);
}
