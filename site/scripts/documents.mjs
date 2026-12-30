// Reads the canonical documents and separates each page title from its body.

import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { slug } from 'github-slugger';
import { DOCS } from './docs-manifest.mjs';

/** The id that Starlight gives to every page title, in place of a heading anchor. */
export const PAGE_TITLE_ID = '_top';

/**
 * Split the H1 that starts a document from its body, because Starlight renders the title
 * from the frontmatter. `titleAnchor` is the anchor that the H1 has on GitHub.
 */
export function readDocument(entry, markdown) {
  const heading = markdown.match(/^# +(.+?)(?: +#+)? *(?:\n+|$)/);
  if (!heading) return { ...entry, title: entry.fallbackTitle, body: markdown };
  const [line, title] = heading;
  return { ...entry, title, titleAnchor: slug(title), body: markdown.slice(line.length) };
}

/** Map of the canonical documents by source path. Optional documents can be missing. */
export function readDocuments(repoRoot) {
  const documents = new Map();
  for (const entry of DOCS) {
    const file = path.join(repoRoot, entry.source);
    if (existsSync(file)) {
      documents.set(entry.source, readDocument(entry, readFileSync(file, 'utf8')));
    } else if (!entry.optional) {
      throw new Error(`Canonical source missing: ${entry.source}`);
    }
  }
  return documents;
}
