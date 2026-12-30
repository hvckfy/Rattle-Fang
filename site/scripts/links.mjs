// Finds and rewrites the links of canonical Markdown for the site.
//
// Sätteri, the parser that Astro renders the pages with, finds the links, so this module
// has no Markdown grammar of its own. It refuses text that looks like a link but is not
// one, and link forms that scripts/check-docs.py does not check. Both follow
// scripts/doc-link-fixtures.json.

import { statSync } from 'node:fs';
import path from 'node:path';
import { RAW_REPO_URL, REPO_BRANCH, REPO_URL, routeFor } from './docs-manifest.mjs';
import { PAGE_TITLE_ID } from './documents.mjs';
import { markdownToMdast } from './renderer.mjs';

const EXTERNAL_RE = /^(?:[a-z][a-z0-9+.-]*:|\/\/)/i;
const HTML_LINK_RE = /<(?:a|img)\b[^>]*\b(?:href|src)\s*=/i;
const INLINE_CONTAINERS = new Set(['paragraph', 'heading', 'tableCell']);

const escapeMarkdown = (text) => text.replace(/[\\<>"&[\]*_`]/g, '\\$&');

/** Whether raw text still has a closed label followed by an opening parenthesis. */
function hasUnrecognizedLink(text) {
  let depth = 0;
  for (const [token] of text.matchAll(/\\[^]|\[|\]\(?/g)) {
    if (token === '[') {
      depth += 1;
    } else if (token[0] === ']' && depth > 0) {
      depth -= 1;
      if (token === '](') return true;
    }
  }
  return false;
}

/** Site target of a link that is written relative to its canonical source file. */
function siteTarget(target, source, isImage, { repoRoot, staged }) {
  if (!target) throw new Error(`${source}: empty link target`);
  if (EXTERNAL_RE.test(target)) return target;

  const [, pathname, query, fragment] = target.match(/^([^?#]*)([^#]*)([^]*)$/);
  const decoded = decodeURIComponent(pathname);
  const resolved = decoded ? path.posix.join(path.posix.dirname(source), decoded) : source;
  const document = staged.get(resolved);
  const linksToTitle =
    document?.titleAnchor && decodeURIComponent(fragment.slice(1)) === document.titleAnchor;
  const suffix = query + (linksToTitle ? `#${PAGE_TITLE_ID}` : fragment);
  if (target.startsWith('#')) return suffix;
  if (
    path.posix.isAbsolute(decoded) ||
    resolved.startsWith('../') ||
    !statSync(path.join(repoRoot, resolved), { throwIfNoEntry: false })?.isFile()
  ) {
    throw new Error(`${source}: no repository file for link target ${target}`);
  }

  if (document && !isImage) return routeFor(document.id) + suffix;
  const encoded = resolved.split('/').map(encodeURIComponent).join('/');
  const root = isImage ? RAW_REPO_URL : `${REPO_URL}/blob`;
  return `${root}/${REPO_BRANCH}/${encoded}${suffix}`;
}

/**
 * Rewrite the links of a Markdown document and label ```rattle fences as Rust.
 *
 * `site` has the repository root and the map of staged documents by source path. A link to
 * the title of a staged document gets the id that the rendered title has. Returns the new
 * Markdown and the target of every link, in document order.
 */
export function rewriteLinks(markdown, source, site) {
  const edits = [];
  const links = [];

  const refuse = (reason, { position }) => {
    const excerpt = markdown.slice(position?.start.offset, position?.end.offset).slice(0, 120);
    throw new Error(`${source}: ${reason}: ${excerpt}`);
  };
  const resource = (target, title) =>
    `(<${escapeMarkdown(target)}>${title ? ` "${escapeMarkdown(title)}"` : ''})`;

  const visitLink = (node) => {
    const start = node.position?.start.offset;
    const labelEnd = node.children.at(-1)?.position?.end.offset ?? start + 1;
    if (!markdown.startsWith('](', labelEnd)) {
      // An autolink has no label or resource to rewrite.
      if (!EXTERNAL_RE.test(node.url)) refuse('unrecognized link', node);
      links.push(node.url);
      return ' ';
    }
    const label = visitInline(node, start + 1, labelEnd);
    const target = siteTarget(node.url, source, false, site);
    links.push(target);
    if (target !== node.url) {
      edits.push([labelEnd + 1, node.position.end.offset, resource(target, node.title)]);
    }
    return ` ${label} `;
  };

  const visitImage = ({ url, title, alt, position }) => {
    const target = siteTarget(url, source, true, site);
    if (target !== url) {
      const image = `![${escapeMarkdown(alt)}]${resource(target, title)}`;
      edits.push([position.start.offset, position.end.offset, image]);
    }
    return ' ';
  };

  // Rewrites the links between two offsets of a node. Returns the raw text there, with
  // spaces for code, HTML and the syntax of recognized links.
  const visitInline = (node, start, end) => {
    let text = '';
    let index = start;
    for (const child of node.children) {
      if (child.type === 'text') continue;
      let replacement = ' ';
      if (child.type === 'link') replacement = visitLink(child);
      else if (child.type === 'image') replacement = visitImage(child);
      else if (child.type === 'html') checkHtml(child);
      else if (child.children) {
        replacement = visitInline(child, child.position.start.offset, child.position.end.offset);
      }
      if (!child.position) continue; // Sätteri can omit the position of an autolink.
      text += markdown.slice(index, child.position.start.offset) + replacement;
      index = child.position.end.offset;
    }
    return text + markdown.slice(index, end);
  };

  const checkHtml = (node) => {
    if (HTML_LINK_RE.test(node.value)) refuse('unsupported HTML link', node);
  };

  const visitBlock = (node) => {
    if (INLINE_CONTAINERS.has(node.type)) {
      const text = visitInline(node, node.position.start.offset, node.position.end.offset);
      if (hasUnrecognizedLink(text)) refuse('unrecognized link', node);
    } else if (node.type === 'definition') {
      refuse('unsupported link definition', node);
    } else if (node.type === 'html') {
      checkHtml(node);
    } else if (node.type === 'code' && node.lang === 'rattle') {
      const language = markdown.indexOf('rattle', node.position.start.offset);
      edits.push([language, language + 'rattle'.length, 'rust']);
    } else {
      node.children?.forEach(visitBlock);
    }
  };
  visitBlock(markdownToMdast(markdown));

  let body = '';
  let index = 0;
  for (const [start, end, text] of edits) {
    body += markdown.slice(index, start) + text;
    index = end;
  }
  return { body: body + markdown.slice(index), links };
}
