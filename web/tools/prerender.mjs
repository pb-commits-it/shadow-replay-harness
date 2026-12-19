import { createHash } from 'node:crypto';
import { existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const rootDir = fileURLToPath(new URL('../..', import.meta.url));
const distDir = resolve(rootDir, 'dist');
const ssrDir = resolve(rootDir, '.build/ssr');

function sha256File(absPath) {
  return createHash('sha256').update(readFileSync(absPath)).digest('hex');
}

function makeDistFetch(baseDir) {
  return async (url) => {
    const cleanRel = String(url).replace(/^\.\//, '').replace(/^\//, '');
    const target = resolve(baseDir, cleanRel);
    if (!target.startsWith(baseDir) || !existsSync(target)) {
      return new Response('Not found', { status: 404 });
    }
    const bytes = readFileSync(target);
    return new Response(bytes, { status: 200 });
  };
}

async function prerender() {
  const pins = {
    bundlesIndexSha256: sha256File(resolve(distDir, 'bundles/latest.json')),
    comparisonSha256: sha256File(resolve(distDir, 'comparisons/latest.json')),
    datasetManifestSha256: sha256File(
      resolve(distDir, 'data/tickets-manifest.json'),
    ),
  };

  const ssrModuleUrl = pathToFileURL(
    resolve(ssrDir, 'prerender-entry.js'),
  ).href;
  const {
    renderScreens,
    injectPrerenderedMarkup,
    fetchAndVerifyViewerDataset,
  } = await import(ssrModuleUrl);

  // Load dataset through the exact same cryptographic bundle verifier used in the browser!
  const dataset = await fetchAndVerifyViewerDataset({
    fetchFn: makeDistFetch(distDir),
    subtleImpl: globalThis.crypto.subtle,
    pins,
  });

  const screens = renderScreens(dataset);
  const templatesCache = new Map();
  for (const { templateFile } of Object.values(screens)) {
    if (!templatesCache.has(templateFile)) {
      templatesCache.set(
        templateFile,
        readFileSync(resolve(distDir, templateFile), 'utf8'),
      );
    }
  }

  for (const [outFile, spec] of Object.entries(screens)) {
    const templateHtml = templatesCache.get(spec.templateFile);
    const injected = injectPrerenderedMarkup({
      templateHtml,
      markup: spec.markup,
      pins,
      prerenderedTicketId: spec.prerenderedTicketId,
      prerenderedModel: spec.prerenderedModel,
    });
    writeFileSync(resolve(distDir, outFile), injected, 'utf8');
  }

  rmSync(resolve(rootDir, '.build'), { recursive: true, force: true });
}

prerender().catch((err) => {
  process.stderr.write(`${String(err?.stack ?? err)}\n`);
  process.exit(1);
});
