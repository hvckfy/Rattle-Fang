// Gives the tables of a staged document their scrollable wrappers.

import { markdownToMdast } from './renderer.mjs';

const WIDE = '<div class="table-region wide" tabindex="0" role="region" aria-label="Scrollable data table">';
const COMPACT = '<div class="table-region compact">';

/** Wrap every table that is not inside another block, such as a list item. */
export function wrapTables(markdown) {
  let body = '';
  let index = 0;
  for (const { type, children, position } of markdownToMdast(markdown).children) {
    if (type !== 'table') continue;
    const start = position.start.offset;
    const end = position.end.offset;
    const [header] = children;
    // The blank lines keep the table in Markdown mode inside the HTML element.
    body += `${markdown.slice(index, start)}${header.children.length > 3 ? WIDE : COMPACT}\n\n`;
    body += `${markdown.slice(start, end)}\n\n</div>\n\n`;
    index = end;
  }
  return body + markdown.slice(index);
}
