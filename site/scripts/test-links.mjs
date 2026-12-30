// Checks links.mjs against the fixtures that it shares with scripts/check-docs.py, and
// the table wrappers.

import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { after, test } from 'node:test';
import { PAGE_TITLE_ID, readDocument } from './documents.mjs';
import { rewriteLinks } from './links.mjs';
import { readPage, titleFailures } from './pages.mjs';
import { createSatteriMarkdownProcessor, markdownToHtml } from './renderer.mjs';
import { wrapTables } from './tables.mjs';

const fixtures = JSON.parse(
  readFileSync(new URL('../../scripts/doc-link-fixtures.json', import.meta.url), 'utf8'),
);
const repoRoot = mkdtempSync(path.join(tmpdir(), 'fang-links-'));
after(() => rmSync(repoRoot, { recursive: true }));
for (const [name, text] of Object.entries(fixtures.files)) {
  mkdirSync(path.dirname(path.join(repoRoot, name)), { recursive: true });
  writeFileSync(path.join(repoRoot, name), text);
}
const staged = new Map(
  Object.entries(fixtures.pages).map(([source, id]) => [
    source,
    readDocument({ source, id }, fixtures.files[source]),
  ]),
);

/** Stage the text as README.md, the way stage-docs.mjs does. */
function stage(markdown) {
  const document = readDocument({ source: 'README.md', id: 'index' }, markdown);
  const site = { repoRoot, staged: new Map([...staged, ['README.md', document]]) };
  return { document, ...rewriteLinks(document.body, document.source, site) };
}
const renderedLinks = (markdown) =>
  readPage(markdownToHtml(markdown).html).links.map(({ href }) => decodeURI(href));

for (const { name, markdown, hrefs, error } of fixtures.links) {
  test(`link: ${name}`, () => {
    if (error) {
      assert.throws(() => stage(markdown), (thrown) => thrown.message.includes(`: ${error}`));
      return;
    }
    const { body, links } = stage(markdown);
    assert.deepEqual(links, hrefs);
    assert.deepEqual(renderedLinks(body), hrefs.map(decodeURI));
  });
}

const processor = await createSatteriMarkdownProcessor({ syntaxHighlight: false });
for (const { markdown, ids, error } of fixtures.headings) {
  test(`staged heading ids: ${JSON.stringify(markdown)}`, async () => {
    const { document, body } = stage(markdown);
    const { code } = await processor.render(body);
    const page = readPage(`<h1 id="${PAGE_TITLE_ID}">${document.title}</h1>${code}`);
    assert.deepEqual([...page.ids.keys()], ids);
    assert.deepEqual(titleFailures(page, document), error ? [error] : []);
  });
}

test('links to missing, absolute and outside paths are refused', () => {
  for (const target of ['missing.md', '/Guide.md', '../Guide.md', 'docs/']) {
    assert.throws(() => stage(`[Guide](${target})`), /no repository file/);
  }
});

test('labels, titles and text around a link are kept', () => {
  const { body } = stage('A · [*See* \\] [x]](Guide.md \'a "b"\'), then `[c](Guide.md)`.');
  assert.equal(
    body,
    'A · [*See* \\] [x]](</Rattle-Fang/guide/> "a \\"b\\""), then `[c](Guide.md)`.',
  );
});

test('images use the raw source and may be inside a link', () => {
  const { body, links } = stage('[![Mark](Guide.md)](docs/Status.md)');
  assert.deepEqual(links, ['/Rattle-Fang/status/']);
  assert.equal(
    body,
    '[![Mark](<https://raw.githubusercontent.com/hvckfy/Rattle-Fang/master/Guide.md>)](</Rattle-Fang/status/>)',
  );
});

test('rattle fences use the Rust grammar', () => {
  assert.equal(stage('```rattle\nlet rattle = 1;\n```').body, '```rust\nlet rattle = 1;\n```');
});

test('only top-level tables get a wrapper, which keeps their links', () => {
  const table = (columns) =>
    `| ${'[Größe](Guide.md) | '.repeat(columns)}\n|${' --- |'.repeat(columns)}\n| ${'1 | '.repeat(columns)}`;
  const { body, links } = stage(`Größe:\n\n${table(3)}\n\n${table(4)}\n\nEnd.`);
  const wrapped = wrapTables(body);
  assert.equal(wrapped.match(/<div class="table-region compact">/g).length, 1);
  const page = readPage(markdownToHtml(wrapped).html);
  assert.equal(page.wideTables, 1);
  assert.deepEqual(page.links.map(({ href }) => href), links);

  for (const text of [`- Item\n\n  ${table(4).replaceAll('\n', '\n  ')}`, `\`\`\`md\n${table(4)}\n\`\`\``]) {
    assert.equal(wrapTables(text), text);
  }
});
