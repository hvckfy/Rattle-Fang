import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { SITE_BASE, routeFor } from './docs-manifest.mjs';
import { readDocuments } from './documents.mjs';
import { rewriteLinks } from './links.mjs';
import { contentLinkFailures, hasLink, pageFailures, readPage, titleFailures } from './pages.mjs';

const siteDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const repoRoot = path.resolve(siteDir, '..');
const distDir = path.join(siteDir, 'dist');
const failures = [];

const staged = readDocuments(repoRoot);
const pages = new Map();
for (const { source, id } of staged.values()) {
  const route = routeFor(id);
  const file = path.join(distDir, route.slice(SITE_BASE.length), 'index.html');
  if (existsSync(file)) pages.set(route, readPage(readFileSync(file, 'utf8')));
  else failures.push(`Missing rendered route for ${source}: ${path.relative(distDir, file)}`);
}

// The sidebar is part of the rendered pages, so its routes and anchors are checked here too.
for (const document of staged.values()) {
  const { source, body } = document;
  const route = routeFor(document.id);
  const page = pages.get(route);
  if (!page) continue;
  const { links } = rewriteLinks(body, source, { repoRoot, staged });
  const pageProblems = [
    ...titleFailures(page, document),
    ...pageFailures(route, pages),
    ...contentLinkFailures(route, page, links),
  ];
  failures.push(...pageProblems.map((problem) => `${source}: ${problem}`));
}

const landing = pages.get(routeFor('index'));
if (landing) {
  if (!hasLink(landing, 'main', routeFor('getting-started'))) {
    failures.push('Landing page is missing its getting started action');
  }
  if (!hasLink(landing, 'content', routeFor('roadmap'))) {
    failures.push('Landing page is missing its roadmap link');
  }
}

const searchBundle = path.join(distDir, 'pagefind', 'pagefind.js');
if (!existsSync(searchBundle)) failures.push('Starlight Pagefind search bundle was not generated');

if (failures.length > 0) {
  console.error(failures.map((failure) => `FAIL: ${failure}`).join('\n'));
  process.exitCode = 1;
} else {
  console.log(`Verified ${pages.size} rendered documents: titles, ids, site links and asset base paths. Found the Pagefind bundle.`);
}
