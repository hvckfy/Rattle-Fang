// Checks the rendered page rules with small HTML documents, and the route table in README.md.

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { DOCS, SITE_BASE, routeFor } from './docs-manifest.mjs';
import { contentLinkFailures, hasLink, pageFailures, readPage, titleFailures } from './pages.mjs';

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
