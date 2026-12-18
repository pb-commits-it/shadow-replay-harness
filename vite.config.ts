import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

const rootDir = fileURLToPath(new URL('.', import.meta.url));
const webDir = resolve(rootDir, 'web');

export default defineConfig({
  root: webDir,
  base: process.env.VITE_BASE ?? './',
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
