#!/usr/bin/env node
/**
 * Postbuild prerender for every page listed in the sitemap.
 *
 * Why: most crawlers execute JS, but social-card scrapers and a few search
 * engines do not. Baking each page into a real HTML file with rendered DOM
 * (including the JSON-LD injected at runtime by useSEO) gives:
 *   - Faster Largest Contentful Paint (no React boot wait)
 *   - 100% reliable structured-data pickup
 *   - Bing / DuckDuckGo / LinkedIn-bot friendly
 *
 * Mechanism: boot Vite preview programmatically, drive Playwright Chromium,
 * wait for hydration sentinels, snapshot the rendered DOM, write to
 * dist/<path>/index.html.
 *
 * Output paths assume host config that serves /<path> → dist/<path>/index.html
 * with SPA fallback for everything else. Most static hosts (Vercel, Netlify,
 * S3+CloudFront, Caddy) do this with a simple try-files rule.
 *
 * Skip mechanism: set PRERENDER_SKIP=1 to opt out (CI matrix, faster local
 * builds, debugging). Failures are non-fatal — a missing prerender just means
 * crawlers fall back to the SPA shell, which is still indexable.
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = dirname(fileURLToPath(import.meta.url));
const root = resolve(__dirname, '..');
const distDir = resolve(root, 'dist');

if (process.env.PRERENDER_SKIP === '1') {
  console.log('[prerender] PRERENDER_SKIP=1 — skipping.');
  process.exit(0);
}

let chromium;
let preview;
try {
  ({ chromium } = await import('@playwright/test'));
  ({ preview } = await import('vite'));
} catch (err) {
  console.warn(`[prerender] dependencies missing — skipping. (${err.message})`);
  process.exit(0);
}

let server;
let exitCode = 0;
try {
  const sitemap = readFileSync(resolve(distDir, 'sitemap.xml'), 'utf8');
  const paths = [...sitemap.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => new URL(m[1]).pathname);
  if (paths.length === 0) throw new Error('dist/sitemap.xml lists no pages');
  const pages = [];

  server = await preview({
    root,
    preview: { port: 0, host: '127.0.0.1', strictPort: false },
  });
  // server.resolvedUrls.local is an array like ["http://127.0.0.1:54xxx/"]
  const url = (server.resolvedUrls?.local ?? [])[0];
  if (!url) throw new Error('vite preview did not report a resolved URL');
  console.log(`[prerender] vite preview on ${url}`);

  const browser = await chromium.launch();
  const ctx = await browser.newContext({
    userAgent:
      'Compass-Prerender/1.0 (compatible; Playwright; +https://compass.example.com)',
  });
  const page = await ctx.newPage();

  for (const path of paths) {
    const target = new URL(path, url).toString();
    console.log(`[prerender] navigating to ${target}`);
    await page.goto(target, { waitUntil: 'networkidle', timeout: 20000 });

    // useSEO injects #seo-jsonld-0, so it is our sentinel that the page booted and set its own tags.
    // Without it, bail rather than ship a stale shell.
    await page.waitForSelector('h1', { timeout: 8000 });
    await page.waitForSelector('script#seo-jsonld-0', { state: 'attached', timeout: 8000 });

    // A page that names another page as canonical is dropped from search results as a duplicate.
    const canonical = await page.getAttribute('link[rel="canonical"]', 'href');
    if (!canonical || new URL(canonical).pathname !== path) {
      throw new Error(`${path} is in the sitemap but its canonical is ${canonical}`);
    }

    const html = await page.evaluate(
      () => '<!doctype html>\n' + document.documentElement.outerHTML
    );
    pages.push({ path, html });
  }

  await browser.close();

  // Written only after every page rendered, so the preview server keeps serving the untouched shell.
  for (const { path, html } of pages) {
    const outPath = resolve(distDir, `.${path}`, 'index.html');
    mkdirSync(dirname(outPath), { recursive: true });
    writeFileSync(outPath, html);

    const sizeKB = (Buffer.byteLength(html) / 1024).toFixed(1);
    const ldCount = (html.match(/application\/ld\+json/g) || []).length;
    console.log(
      `[prerender] wrote ${outPath} (${sizeKB} KB, ${ldCount} JSON-LD blocks)`
    );
  }
} catch (err) {
  console.error('[prerender] failed:', err.message);
  exitCode = 1;
} finally {
  if (server) {
    await new Promise((res) => server.httpServer.close(() => res()));
  }
}

process.exit(exitCode);
