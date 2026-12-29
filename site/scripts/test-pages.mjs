// Checks the rendered page rules with small HTML documents, and the route table in README.md.

import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { test } from 'node:test';
import {
  DOCS,
  REPO_URL,
  ROADMAP_BENCHMARKS_ANCHOR,
  SITE_BASE,
  routeFor,
  sidebarHrefs,
} from './docs-manifest.mjs';
import { readDocuments } from './documents.mjs';
import { diagramFailures, figureUrl, figuresOf } from './figures.mjs';
import {
  contentLinkFailures,
  figureFailures,
  hasLink,
  pageFailures,
  readPage,
  sidebarFailures,
  titleFailures,
} from './pages.mjs';

const home = routeFor('index');
const guide = routeFor('getting-started');

const document = (main, navigation = '') =>
  '<!doctype html><html><head><link rel="icon" href="/Rattle-Fang/favicon.svg"></head><body>' +
  `<nav>${navigation}</nav><main><h1 id="_top">Fang</h1>${main}</main></body></html>`;

/** Failures of a home page that is rendered next to a getting started page. */
function failuresOf(homeHtml, guideHtml = document('<h2 id="installation">Installation</h2>')) {
  const pages = new Map([[home, readPage(homeHtml)], [guide, readPage(guideHtml)]]);
  return pageFailures(home, pages);
}

test('the landing action must be a real link in the main block', () => {
  assert.ok(hasLink(readPage(document(`<a class="primary" href="${guide}">Start</a>`)), 'main', guide));
  for (const html of [
    document(`<p>Open ${guide} to start.</p>`),
    document('<p>Start</p>', `<a href="${guide}">Start</a>`),
    document(`<a data-href="${guide}">Start</a>`),
    document(`<a title="${guide}">Start</a>`),
    document(`<!-- <a href="${guide}">Start</a> -->`),
    document(`<div class="sl-markdown-content"><a href="${guide}">Start</a></div>`),
  ]) {
    assert.ok(html.includes(guide), 'a search for the path alone accepts this page');
    assert.ok(!hasLink(readPage(html), 'main', guide), html);
  }
});

test('an anchor must be the id of exactly one element', () => {
  const link = document(`<a href="${guide}#installation">Install</a>`);
  assert.deepEqual(failuresOf(link), []);
  for (const target of [
    '<h2 data-id="installation">Installation</h2>',
    '<h2>id="installation"</h2>',
    '<h2 id="install">Installation</h2>',
  ]) {
    assert.deepEqual(failuresOf(link, document(target)), [
      `missing anchor for link: ${guide}#installation`,
    ]);
  }
  assert.deepEqual(failuresOf(document('<p id="a"></p><p id="a"></p>')), ['duplicate id: a']);
});

test('site links must lead to a rendered page and assets must use the base path', () => {
  assert.deepEqual(failuresOf(document('<a href="#_top">Top</a><a href="https://example.com/x">X</a>')), []);
  assert.deepEqual(failuresOf(document('<a href="/getting-started/">Start</a>')), [
    'no rendered page for link: /getting-started/',
  ]);
  assert.deepEqual(failuresOf(document('<img src="/fang.svg">')), [
    'asset outside the site base: /fang.svg',
  ]);
});

test('the sidebar must have every configured link, in order', () => {
  const hrefs = sidebarHrefs({ benchmarksStaged: true });
  assert.ok(hrefs.includes(`${guide}#installation`));
  assert.ok(hrefs.includes(`${REPO_URL}/tree/master/tests/consumer`));
  const failures = (targets) => {
    const items = targets.map((href) => `<li><a href="${href}">Page</a></li>`).join('');
    const links = `<ul class="top-level">${items}</ul><a href="${REPO_URL}">GitHub</a>`;
    return sidebarFailures(readPage(document('', links)), hrefs);
  };
  assert.deepEqual(failures(hrefs), []);
  for (const index of [0, 5, hrefs.length - 1]) {
    assert.equal(failures(hrefs.toSpliced(index, 1)).length, 1, hrefs[index]);
  }
  assert.equal(failures(hrefs.toReversed()).length, 1);
});

test('a page must have exactly its own figures, each with a full-size link', () => {
  const [name] = figuresOf('getting-started');
  const url = figureUrl(name);
  const figure = (image, link) =>
    `<div class="sl-markdown-content"><figure class="fang-figure"><img src="${image}">` +
    `<a href="${link}">Open</a></figure></div>`;
  const failures = (main) => figureFailures(readPage(document(main)), [url]);
  assert.deepEqual(failures(figure(url, url)), []);
  assert.deepEqual(failuresOf(document(figure(url, url))), []);
  assert.deepEqual(contentLinkFailures(home, readPage(document(figure(url, url))), []), []);

  const other = figureUrl('unknown');
  assert.equal(failures('').length, 2);
  assert.equal(failures(figure(url, other)).length, 1);
  assert.equal(failures(figure(other, url)).length, 1);
  assert.equal(failures(figure(url, url).repeat(2)).length, 2);
  // Outside a figure, a link to the image is an ordinary site link without a page.
  assert.deepEqual(failuresOf(document(`<a href="${url}">Open</a>`)), [
    `no rendered page for link: ${url}`,
  ]);
});

test('only an optional document may be missing, together with its diagrams', (context) => {
  const root = mkdtempSync(path.join(tmpdir(), 'fang-pages-'));
  context.after(() => rmSync(root, { recursive: true }));
  for (const { source } of DOCS.filter(({ optional }) => !optional)) {
    mkdirSync(path.dirname(path.join(root, source)), { recursive: true });
    writeFileSync(path.join(root, source), `# ${source}\n`);
  }
  const stagedIds = () => [...readDocuments(root).values()].map(({ id }) => id);
  const readDiagram = (missing) => (name) => (missing.includes(name) ? '' : '<svg ><title>A</title></svg>');
  const benchmarks = figuresOf('benchmarks');
  assert.ok(benchmarks.length > 0);

  const withoutBenchmarks = stagedIds();
  assert.ok(!withoutBenchmarks.includes('benchmarks'));
  assert.deepEqual(diagramFailures(withoutBenchmarks, readDiagram(benchmarks)), []);
  const [required] = figuresOf('getting-started');
  assert.deepEqual(diagramFailures(withoutBenchmarks, readDiagram([required])), [
    `Missing or invalid diagram: ${figureUrl(required)}`,
  ]);
  const hrefs = sidebarHrefs({ benchmarksStaged: false });
  assert.ok(hrefs.includes(`${routeFor('roadmap')}#${ROADMAP_BENCHMARKS_ANCHOR}`));
  assert.ok(!hrefs.some((href) => href.startsWith(routeFor('benchmarks'))));

  writeFileSync(path.join(root, 'docs/benchmarks.md'), '# Benchmarks\n');
  assert.equal(diagramFailures(stagedIds(), readDiagram(benchmarks)).length, benchmarks.length);
  rmSync(path.join(root, 'PLAN.md'));
  assert.throws(stagedIds, /Canonical source missing: PLAN\.md/);
});

test('the document title must be the only h1 and have the title id', () => {
  const failures = (html) => titleFailures(readPage(html), { title: 'Fang', titleAnchor: 'fang' });
  assert.deepEqual(failures(document('')), []);
  for (const html of [
    '<title>Fang</title><p>&lt;h1 id="_top">Fang</p>',
    '<h1 id="fang-page">Fang</h1>',
    '<h1 id="_top">Other</h1>',
    document('<h1>Second</h1>'),
  ]) {
    assert.equal(failures(html).length, 1, html);
  }
});

test('rendered prose must have the links of its source, in order', () => {
  const page = readPage(
    document(
      `<div class="sl-markdown-content"><h2 id="a">A</h2><a class="sl-anchor-link" href="#a">#</a>` +
        `<a href="${guide}">Start</a><a href="https://example.com/a%28b%29">B</a></div>`,
      '<a href="#_top">Top</a>',
    ),
  );
  assert.deepEqual(contentLinkFailures(home, page, [guide, 'https://example.com/a(b)']), []);
  assert.equal(contentLinkFailures(home, page, [guide]).length, 1);
  assert.equal(contentLinkFailures(home, page, [`${guide}#installation`, 'https://example.com/']).length, 1);
});

test('the route table in README.md matches the manifest', () => {
  const readme = readFileSync(new URL('../README.md', import.meta.url), 'utf8');
  const rows = [...readme.matchAll(/^\| `([^`]+)`[^|]*\| `([^`]+)`/gm)].map((row) => row.slice(1));
  assert.deepEqual(
    rows,
    DOCS.map(({ source, id }) => [source, routeFor(id).slice(SITE_BASE.length)]),
  );
});
