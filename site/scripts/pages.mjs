// Reads the rendered pages of canonical documents with an HTML parser. Checks their
// titles, ids, navigation, figures and links to rendered pages, and the base path of
// their assets.

import { SITE_BASE, SITE_ORIGIN } from './docs-manifest.mjs';
import { PAGE_TITLE_ID } from './documents.mjs';
import { htmlToHast } from './renderer.mjs';

const textOf = (node) => node.value ?? (node.children ?? []).map(textOf).join('');

/**
 * Collect the ids, h1 elements, links, asset targets and figure images of a page, and count
 * its tables with a scrollable wrapper. An asset target is the `href` or `src` of any
 * element other than a link.
 *
 * The region of a link is `content` for canonical prose, `figure` for a generated figure,
 * `heading` for the anchor link that Starlight adds to a heading, `main` for the rest of the
 * main block, such as the landing page actions, `sidebar` for the site navigation, and
 * `other` for everything else.
 */
export function readPage(html) {
  const page = { ids: new Map(), links: [], assets: [], titles: [], figureImages: [], wideTables: 0 };
  const visit = (node, parentRegion, parentClasses = []) => {
    let region = parentRegion;
    let classes = [];
    if (node.type === 'element') {
      const { id, href, src, className = [] } = node.properties;
      classes = className;
      if (node.tagName === 'main') region = 'main';
      if (node.tagName === 'ul' && className.includes('top-level')) region = 'sidebar';
      if (className.includes('sl-markdown-content')) region = 'content';
      if (node.tagName === 'figure' && className.includes('fang-figure')) region = 'figure';
      if (className.includes('sl-anchor-link')) region = 'heading';
      if (node.tagName === 'h1') page.titles.push({ id, text: textOf(node) });
      if (id !== undefined) page.ids.set(id, (page.ids.get(id) ?? 0) + 1);
      if (node.tagName === 'a') {
        if (href !== undefined) page.links.push({ href, region });
      } else if (href ?? src) {
        page.assets.push(href ?? src);
        if (region === 'figure') page.figureImages.push(src);
      }
      if (node.tagName === 'table' && parentClasses.includes('table-region') && parentClasses.includes('wide')) {
        page.wideTables += 1;
      }
    }
    node.children?.forEach((child) => visit(child, region, classes));
  };
  visit(htmlToHast(html), 'other');
  return page;
}

export function hasLink(page, region, target) {
  return page.links.some((link) => link.region === region && link.href === target);
}

/**
 * Check the rendered title of a document.
 *
 * GitHub counts the title when it numbers repeated headings, but Starlight does not. A
 * heading that repeats the title would have different anchors on both, so it is refused.
 */
export function titleFailures({ titles, ids }, { title, titleAnchor }) {
  const failures = [];
  if (titles.length !== 1 || titles[0].id !== PAGE_TITLE_ID || titles[0].text !== title) {
    failures.push(`the only h1 must be "${title}" with the id ${PAGE_TITLE_ID}`);
  }
  if (ids.has(titleAnchor)) failures.push(`a heading repeats the title anchor: ${titleAnchor}`);
  return failures;
}

/**
 * Check the ids of a page, its links to this site and the base path of its assets.
 *
 * `pages` maps the route of every rendered page to its `readPage` result. External links
 * and the existence of asset files are not checked. `figureFailures` checks the links of the
 * generated figures, which lead to image files and not to pages.
 */
export function pageFailures(route, pages) {
  const { ids, links, assets } = pages.get(route);
  const failures = [];
  for (const [id, count] of ids) {
    if (count > 1) failures.push(`duplicate id: ${id}`);
  }
  for (const target of assets) {
    if (/^\/(?!\/)/.test(target) && !target.startsWith(`${SITE_BASE}/`)) {
      failures.push(`asset outside the site base: ${target}`);
    }
  }
  for (const { href, region } of links) {
    if (region === 'figure') continue;
    const url = new URL(href, `${SITE_ORIGIN}${route}`);
    if (url.origin !== SITE_ORIGIN) continue;
    const page = pages.get(url.pathname);
    if (!page) failures.push(`no rendered page for link: ${href}`);
    else if (url.hash && !page.ids.has(decodeURIComponent(url.hash.slice(1)))) {
      failures.push(`missing anchor for link: ${href}`);
    }
  }
  return failures;
}

const linksOf = (page, region) =>
  page.links.filter((link) => link.region === region).map(({ href }) => href);

/** Check that a page shows each expected figure once, with a link to the full-size image. */
export function figureFailures(page, urls) {
  const expected = [...urls].sort().join(' ');
  const failures = [];
  for (const [kind, actual] of [
    ['images', page.figureImages],
    ['full-size links', linksOf(page, 'figure')],
  ]) {
    if ([...actual].sort().join(' ') !== expected) {
      failures.push(`figure ${kind} are "${actual.join(' ')}", not "${urls.join(' ')}"`);
    }
  }
  return failures;
}

/** Report the first difference between two link lists, because it shifts all later links. */
function firstDifference(kind, origin, actual, expected) {
  for (let index = 0; index < Math.max(actual.length, expected.length); index += 1) {
    if (actual[index] !== expected[index]) {
      return [`${kind} link ${index + 1} is ${actual[index]}, but ${origin} ${expected[index]}`];
    }
  }
  return [];
}

/** Compare the rendered sidebar with the links that the manifest configures. */
export function sidebarFailures(page, hrefs) {
  return firstDifference('sidebar', 'the manifest has', linksOf(page, 'sidebar'), hrefs);
}

/** Compare the links of the rendered prose with the targets that its source resolves to. */
export function contentLinkFailures(route, page, targets) {
  const normalize = (href) => decodeURI(new URL(href, `${SITE_ORIGIN}${route}`).href);
  return firstDifference(
    'content',
    'its source resolves to',
    linksOf(page, 'content').map(normalize),
    targets.map(normalize),
  );
}
