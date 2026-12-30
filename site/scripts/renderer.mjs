// The Markdown packages that Astro renders the pages with.
//
// The locked tree has several versions of them. Starlight requires an older `satteri`, and
// npm puts that one at the top, where a plain import finds it. This module resolves the
// packages from Astro instead, so the checks read Markdown the way the build does.

import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';

const processorPath = createRequire(import.meta.resolve('astro')).resolve('@astrojs/markdown-satteri');
const satteriPath = createRequire(processorPath).resolve('satteri');

export const { createSatteriMarkdownProcessor } = await import(pathToFileURL(processorPath));
export const { htmlToHast, markdownToHtml, markdownToMdast } = await import(pathToFileURL(satteriPath));
