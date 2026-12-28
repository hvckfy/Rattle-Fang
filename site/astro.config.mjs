import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import starlight from '@astrojs/starlight';
import { defineConfig } from 'astro/config';
import { buildSidebar, REPO_BRANCH, REPO_URL, SITE_BASE } from './scripts/docs-manifest.mjs';

const siteDir = path.dirname(fileURLToPath(import.meta.url));
// The canonical benchmark page is staged and linked only when it is tracked.
const benchmarksStaged = existsSync(path.join(siteDir, '..', 'docs', 'benchmarks.md'));

// Fail loudly instead of silently building an empty site when Astro is invoked
// without the staging step (the npm scripts always stage first).
if (!existsSync(path.join(siteDir, 'src', 'content', 'docs'))) {
  throw new Error(
    'Staged documentation is missing. Run `npm run build`, `npm run dev`, or `npm run stage` first.',
  );
}

// Keep native table semantics inside a keyboard-scrollable viewport.
function tableRegions() {
  function visit(node) {
    if (!node.children) return;
    node.children = node.children.map((child) => {
      if (child.tagName !== 'table') {
        visit(child);
        return child;
      }
      const head = child.children.find((part) => part.tagName === 'thead');
      const row = head?.children.find((part) => part.tagName === 'tr');
      const cells = row?.children.filter((part) => part.tagName === 'th') ?? [];
      const wide = cells.length > 3;
      return {
        type: 'element',
        tagName: 'div',
        properties: {
          className: ['table-region', wide ? 'wide' : 'compact'],
          ...(wide && { tabIndex: 0, role: 'region', ariaLabel: 'Scrollable data table' }),
        },
        children: [child],
      };
    });
  }
  return visit;
}

export default defineConfig({
  site: 'https://hvckfy.github.io',
  base: SITE_BASE,
  markdown: { rehypePlugins: [tableRegions] },
  integrations: [
    starlight({
      title: 'Fang',
      description:
        'Documentation for Fang, an experimental HTTP framework for Rattle: verified capabilities, limitations, and roadmap.',
      // Decorative mark: the visible site title next to it provides the accessible name.
      logo: { src: './src/assets/fang.svg', alt: '' },
      favicon: '/favicon.svg',
      customCss: ['./src/styles/custom.css'],
      social: [{ icon: 'github', label: 'GitHub', href: REPO_URL }],
      head: [
        // Browser chrome matches the page background for the default auto theme.
        {
          tag: 'meta',
          attrs: { name: 'theme-color', content: '#131b18', media: '(prefers-color-scheme: dark)' },
        },
        {
          tag: 'meta',
          attrs: { name: 'theme-color', content: '#ffffff', media: '(prefers-color-scheme: light)' },
        },
      ],
      // Every staged page overrides this with its canonical source edit URL.
      editLink: { baseUrl: `${REPO_URL}/edit/${REPO_BRANCH}/` },
      sidebar: buildSidebar({ benchmarksStaged }),
      // Reference pages are navigated via the sidebar and section anchors, not a
      // linear tutorial order; prev/next would step through same-page anchors.
      pagination: false,
      // Stock Starlight capabilities, kept explicit: Pagefind full-text search,
      // Expressive Code syntax highlighting with copy buttons, built-in
      // light/dark/auto theme switching, and responsive layout.
      pagefind: true,
      expressiveCode: true,
    }),
  ],
});