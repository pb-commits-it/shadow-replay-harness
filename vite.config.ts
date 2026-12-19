import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

const rootDir = fileURLToPath(new URL('.', import.meta.url));
const webDir = resolve(rootDir, 'web');

function sha256File(relPath: string): string {
  return createHash('sha256')
    .update(readFileSync(resolve(rootDir, relPath)))
    .digest('hex');
}

const pinnedBundlesIndexSha256 = sha256File('bundles/latest.json');
const pinnedComparisonSha256 = sha256File('comparisons/latest.json');
const pinnedDatasetManifestSha256 = sha256File('data/tickets/manifest.json');

export default defineConfig({
  root: webDir,
  base: process.env.VITE_BASE ?? './',
  define: {
    __PINNED_BUNDLES_INDEX_SHA256__: JSON.stringify(pinnedBundlesIndexSha256),
    __PINNED_COMPARISON_SHA256__: JSON.stringify(pinnedComparisonSha256),
    __PINNED_DATASET_MANIFEST_SHA256__: JSON.stringify(
      pinnedDatasetManifestSha256,
    ),
  },
  oxc: { jsx: { runtime: 'automatic', importSource: 'preact' } },
  build: {
    outDir: resolve(rootDir, 'dist'),
    emptyOutDir: true,
    target: 'es2022',
    modulePreload: { polyfill: false },
    assetsInlineLimit: 0,
    reportCompressedSize: true,
    rollupOptions: {
      input: {
        index: resolve(webDir, 'index.html'),
        report: resolve(webDir, 'report.html'),
        tickets: resolve(webDir, 'tickets.html'),
        trace: resolve(webDir, 'trace.html'),
        method: resolve(webDir, 'method.html'),
      },
    },
  },
  test: {
    root: rootDir,
    include: ['web/test/**/*.test.ts'],
    environment: 'node',
  },
});
