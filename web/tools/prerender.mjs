import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const rootDir = fileURLToPath(new URL('../..', import.meta.url));
const distDir = resolve(rootDir, 'dist');
const ssrDir = resolve(rootDir, '.build/ssr');

async function prerender() {
  const dataset = JSON.parse(
    readFileSync(resolve(distDir, 'data/viewer-dataset.json'), 'utf8'),
  );
  const ssrModuleUrl = pathToFileURL(
    resolve(ssrDir, 'prerender-entry.js'),
  ).href;
  const { renderScreens } = await import(ssrModuleUrl);
  const renderedByPage = renderScreens(dataset);

  for (const [pageFile, markup] of Object.entries(renderedByPage)) {
    const htmlPath = resolve(distDir, pageFile);
    const original = readFileSync(htmlPath, 'utf8');
    if (!original.includes('<div id="app"></div>')) {
      throw new Error(`Expected empty <div id="app"></div> in ${pageFile}`);
    }
    const injected = original.replace(
      '<div id="app"></div>',
      `<div id="app">${markup}</div>`,
    );
    writeFileSync(htmlPath, injected, 'utf8');
  }

  rmSync(resolve(rootDir, '.build'), { recursive: true, force: true });
}

prerender().catch((err) => {
  process.stderr.write(`${String(err?.stack ?? err)}\n`);
  process.exit(1);
});
