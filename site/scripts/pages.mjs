// Reads rendered pages with an HTML parser and checks their links, anchors and assets.

import { htmlToHast } from 'satteri';
import { SITE_BASE, SITE_ORIGIN } from './docs-manifest.mjs';

/**
 * Collect the ids, links, asset targets and h1 count of a page in one walk.
 *
 * The region of a link is `content` for canonical prose, `heading` for the anchor link
 * that Starlight adds to a heading, `main` for the rest of the main block, such as the
 * landing page actions, and `navigation` for everything else.
 */
export function readPage(html) {
  const page = { ids: new Map(), links: [], assets: [], primaryHeadings: 0 };
  const visit = (node, parentRegion) => {
    let region = parentRegion;
    if (node.type === 'element') {
      const { id, href, src, className = [] } = node.properties;
      if (node.tagName === 'main') region = 'main';
      if (className.includes('sl-markdown-content')) region = 'content';
      if (className.includes('sl-anchor-link')) region = 'heading';
      if (node.tagName === 'h1') page.primaryHeadings += 1;
      if (id !== undefined) page.ids.set(id, (page.ids.get(id) ?? 0) + 1);
      if (node.tagName === 'a') {
        if (href !== undefined) page.links.push({ href, region });
      } else if (href ?? src) {
        page.assets.push(href ?? src);
      }
    }
    node.children?.forEach((child) => visit(child, region));
  };
  visit(htmlToHast(html), 'navigation');
  return page;
}

export function hasLink(page, region, target) {
  return page.links.some((link) => link.region === region && link.href === target);
}

/** Problems of one page. `pages` maps the route of every rendered page to its `readPage` result. */
export function pageFailures(route, pages) {
  const { ids, links, assets, primaryHeadings } = pages.get(route);
  const failures = [];
  if (primaryHeadings === 0) failures.push('no primary heading');
  for (const [id, count] of ids) {
    if (count > 1) failures.push(`duplicate id: ${id}`);
  }
  for (const target of assets) {
    if (/^\/(?!\/)/.test(target) && !target.startsWith(`${SITE_BASE}/`)) {
      failures.push(`asset outside the site base: ${target}`);
    }
  }
  for (const { href } of links) {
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

/** Compare the links of the rendered prose with the targets that its source resolves to. */
export function contentLinkFailures(route, page, targets) {
  const normalize = (href) => decodeURI(new URL(href, `${SITE_ORIGIN}${route}`).href);
  const rendered = page.links.filter(({ region }) => region === 'content');
  const failures = [];
  for (let index = 0; index < Math.max(rendered.length, targets.length); index += 1) {
    const expected = targets[index];
    const actual = rendered[index]?.href;
    if (expected === undefined || actual === undefined || normalize(expected) !== normalize(actual)) {
      // Later links are shifted too, so the first difference is the useful one.
      failures.push(`content link ${index + 1} is ${actual}, but its source resolves to ${expected}`);
      break;
    }
  }
  return failures;
}
