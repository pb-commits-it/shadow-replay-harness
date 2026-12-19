import { execFileSync } from 'node:child_process';
import { createServer } from 'node:http';
import {
  existsSync,
  mkdirSync,
  readFileSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import lighthouse from 'lighthouse';
import puppeteer from 'puppeteer-core';

const rootDir = fileURLToPath(new URL('../..', import.meta.url));
const distDir = resolve(rootDir, 'dist');
const axeSource = readFileSync(
  resolve(rootDir, 'node_modules/axe-core/axe.min.js'),
  'utf8',
);
const datasetManifest = JSON.parse(
  readFileSync(resolve(rootDir, 'data/tickets/manifest.json'), 'utf8'),
);
const bundlesIndex = JSON.parse(
  readFileSync(resolve(rootDir, 'bundles/latest.json'), 'utf8'),
);

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.woff2': 'font/woff2',
  '.svg': 'image/svg+xml',
  '.sse': 'text/event-stream; charset=utf-8',
  '.txt': 'text/plain; charset=utf-8',
};

function readGitHeadSha() {
  try {
    return execFileSync('git', ['rev-parse', 'HEAD'], {
      cwd: rootDir,
      encoding: 'utf8',
    }).trim();
  } catch {
    return 'unknown';
  }
}

function loadSubjectBundleReports() {
  const reportsByModel = {};
  for (const entry of bundlesIndex.subject_models ?? []) {
    const manifest = JSON.parse(
      readFileSync(resolve(rootDir, entry.manifest_path), 'utf8'),
    );
    const rawIdx = JSON.parse(
      readFileSync(
        resolve(rootDir, entry.bundle_dir, manifest.evaluation.raw.file),
        'utf8',
      ),
    );
    const reportDoc = JSON.parse(
      readFileSync(resolve(rootDir, entry.bundle_dir, rawIdx.report.file), 'utf8'),
    );
    reportsByModel[entry.model_id] = reportDoc;
  }
  return reportsByModel;
}

function assertNoActiveHeadlessBrowserOnSharedMac() {
  if (process.env.CI === 'true') return;
  try {
    const out = execFileSync('pgrep', ['-fl', 'lighthouse|headless=new'], {
      encoding: 'utf8',
    }).trim();
    if (out) {
      throw new Error(
        `Refusing to launch a second headless browser while another is active:\n${out}`,
      );
    }
  } catch (err) {
    if (err && typeof err === 'object' && 'status' in err && err.status === 1) {
      return;
    }
    throw err;
  }
}

function findChromeExecutable() {
  const candidates = [
    process.env.CHROME_PATH,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
  ].filter(Boolean);
  for (const p of candidates) {
    if (p && existsSync(p)) return p;
  }
  throw new Error('No local Chrome/Chromium binary found for verify-ui.mjs');
}

function startStaticServer(dir) {
  return new Promise((resolveServer, rejectServer) => {
    const server = createServer((req, res) => {
      try {
        const parsed = new URL(req.url ?? '/', 'http://127.0.0.1');
        let rel = decodeURIComponent(parsed.pathname);
        if (rel === '/') rel = '/index.html';
        const safeRel = normalize(rel).replace(/^(\.\.(\/|\\|$))+/, '');
        const filePath = join(dir, safeRel);
        if (
          !filePath.startsWith(dir) ||
          !existsSync(filePath) ||
          statSync(filePath).isDirectory()
        ) {
          res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          res.end('Not found');
          return;
        }
        const ext = extname(filePath).toLowerCase();
        const mime = MIME_TYPES[ext] ?? 'application/octet-stream';
        res.writeHead(200, {
          'Content-Type': mime,
          'Cache-Control': 'no-store',
        });
        res.end(readFileSync(filePath));
      } catch (err) {
        res.writeHead(500, { 'Content-Type': 'text/plain; charset=utf-8' });
        res.end(String(err));
      }
    });
    server.on('error', rejectServer);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      if (!addr || typeof addr === 'string') {
        rejectServer(new Error('Unexpected server address'));
        return;
      }
      resolveServer({
        server,
        baseUrl: `http://127.0.0.1:${addr.port}`,
      });
    });
  });
}

function checkHonestyText(
  pageName,
  visibleText,
  { recordedRunsPresent, isExampleTrace = false },
) {
  const errors = [];
  const lower = visibleText.toLowerCase();

  if (/\bverified\b/i.test(lower)) {
    errors.push(`${pageName}: forbidden word "verified" found in visible text`);
  }
  if (/\blive\b/i.test(lower)) {
    errors.push(`${pageName}: forbidden word "live" found in visible text`);
  }

  const strippedRecorded = lower
    .replaceAll('field-kit recorded verify', '')
    .replaceAll('field.recorded-run.v1', '');
  if (/\brecorded\b/i.test(strippedRecorded)) {
    errors.push(
      `${pageName}: word "recorded" outside "field-kit recorded verify" / schema name found`,
    );
  }

  if (recordedRunsPresent && !isExampleTrace) {
    if (/to be measured/i.test(lower)) {
      errors.push(
        `${pageName}: stale placeholder "to be measured" found when recorded_runs_present is true`,
      );
    }
    if (/not run yet/i.test(lower)) {
      errors.push(
        `${pageName}: stale placeholder "not run yet" found when recorded_runs_present is true`,
      );
    }
    if (/\bmeasured\b/i.test(lower)) {
      errors.push(`${pageName}: unexpected word "measured" found in visible text`);
    }
  } else {
    const strippedMeasured = lower.replaceAll('to be measured', '');
    if (/\bmeasured\b/i.test(strippedMeasured)) {
      errors.push(`${pageName}: word "measured" outside "to be measured" found`);
    }
  }
  return errors;
}

async function run() {
  if (!existsSync(resolve(distDir, 'report.html'))) {
    throw new Error('dist/report.html missing; run `npm run build` first.');
  }
  assertNoActiveHeadlessBrowserOnSharedMac();

  const recordedRunsPresent = Boolean(bundlesIndex.recorded_runs_present);
  const subjectReports = loadSubjectBundleReports();

  const cliOutArg = process.argv[2];
  const outDir = cliOutArg
    ? resolve(cliOutArg)
    : process.env.UI_EVIDENCE_DIR
      ? resolve(process.env.UI_EVIDENCE_DIR)
      : null;
  if (outDir) {
    mkdirSync(outDir, { recursive: true });
  }

  const headSha = readGitHeadSha();
  const { server, baseUrl } = await startStaticServer(distDir);
  const chromePath = findChromeExecutable();
  const browser = await puppeteer.launch({
    executablePath: chromePath,
    headless: true,
    args: ['--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage'],
  });

  const summary = {
    headSha,
    recordedRunsPresent,
    prerenderNoJs: {},
    pages: [],
    interactions: {},
    lighthouseMobile: null,
    failures: [],
  };

  try {
    const pagesToCheck = [
      'index.html',
      'report.html',
      'tickets.html',
      'trace.html',
      'method.html',
    ];
    const viewports = [
      { label: 'desktop', width: 1440, height: 900, isMobile: false },
      { label: 'mobile', width: 390, height: 844, isMobile: true },
    ];

    // Check 0: Verify build-time prerendering paints all 5 entry screens with JavaScript disabled (D10, M3)
    const noJsTab = await browser.newPage();
    await noJsTab.setJavaScriptEnabled(false);
    await noJsTab.setViewport({ width: 1440, height: 900 });
    for (const pageFile of pagesToCheck) {
      await noJsTab.goto(`${baseUrl}/${pageFile}`, {
        waitUntil: 'networkidle0',
      });
      const hasMain = await noJsTab.$('main#main');
      const h1Text = await noJsTab.$eval('h1', (el) =>
        (el.textContent ?? '').trim(),
      );
      const plateCount = await noJsTab.$$eval(
        '.fk-plate, field-demo-label',
        (els) => els.length,
      );
      summary.prerenderNoJs[pageFile] = {
        hasMain: Boolean(hasMain),
        h1: h1Text,
        plateCount,
      };
      if (!hasMain || !h1Text || plateCount < 2) {
        summary.failures.push(
          `${pageFile}: failed build-time prerender check with JavaScript disabled`,
        );
      }
    }
    await noJsTab.close();

    const tab = await browser.newPage();

    for (const pageFile of pagesToCheck) {
      for (const vp of viewports) {
        const consoleErrors = [];
        const pageErrors = [];
        const badResponses = [];

        const onConsole = (msg) => {
          if (msg.type() === 'error') consoleErrors.push(msg.text());
        };
        const onPageError = (err) => pageErrors.push(String(err));
        const onResponse = (res) => {
          if (res.status() >= 400 && !res.url().endsWith('/favicon.ico')) {
            badResponses.push(`${res.status()} ${res.url()}`);
          }
        };

        tab.on('console', onConsole);
        tab.on('pageerror', onPageError);
        tab.on('response', onResponse);

        await tab.setViewport({
          width: vp.width,
          height: vp.height,
          isMobile: vp.isMobile,
        });
        await tab.emulateMediaFeatures([
          { name: 'prefers-reduced-motion', value: 'no-preference' },
        ]);
        await tab.goto(`${baseUrl}/${pageFile}`, {
          waitUntil: 'networkidle0',
        });
        await tab.waitForSelector('main#main', { timeout: 5000 });
        await tab.evaluate(() => document.fonts.ready);

        await tab.evaluate(axeSource);
        const axeResults = await tab.evaluate(async () => {
          // @ts-expect-error axe injected into window
          return await window.axe.run(document);
        });

        const metrics = await tab.evaluate(() => {
          const docEl = document.documentElement;
          const plates = Array.from(
            document.querySelectorAll('.fk-plate, field-demo-label'),
          ).map((el) => el.textContent?.trim() ?? '');
          const clone = document.body.cloneNode(true);
          clone
            .querySelectorAll(
              '.ask, .card-ask, blockquote.msg, pre.code, [data-untrusted-model-text]',
            )
            .forEach((el) => el.remove());
          return {
            scrollWidth: docEl.scrollWidth,
            innerWidth: window.innerWidth,
            overflowPx: docEl.scrollWidth - window.innerWidth,
            plates,
            visibleText: clone.textContent ?? '',
          };
        });

        const seriousOrCritical = axeResults.violations.filter(
          (v) => v.impact === 'critical' || v.impact === 'serious',
        );
        const honestyErrors = checkHonestyText(
          `${pageFile}@${vp.label}`,
          metrics.visibleText,
          { recordedRunsPresent, isExampleTrace: false },
        );

        if (outDir && pageFile !== 'index.html') {
          const shotName = `${pageFile.replace('.html', '')}-${vp.label}.png`;
          await tab.screenshot({
            path: resolve(outDir, shotName),
            fullPage: true,
          });
        }

        const record = {
          page: pageFile,
          viewport: `${vp.width}x${vp.height}`,
          consoleErrors,
          pageErrors,
          badResponses,
          overflowPx: metrics.overflowPx,
          plateCount: metrics.plates.length,
          axeTotalViolations: axeResults.violations.length,
          axeSeriousOrCritical: seriousOrCritical.map((v) => ({
            id: v.id,
            impact: v.impact,
            nodes: v.nodes.length,
          })),
          honestyErrors,
        };
        summary.pages.push(record);

        if (consoleErrors.length > 0) {
          summary.failures.push(
            `${pageFile}@${vp.label}: console errors: ${consoleErrors.join('; ')}`,
          );
        }
        if (pageErrors.length > 0) {
          summary.failures.push(
            `${pageFile}@${vp.label}: page errors: ${pageErrors.join('; ')}`,
          );
        }
        if (badResponses.length > 0) {
          summary.failures.push(
            `${pageFile}@${vp.label}: HTTP >=400: ${badResponses.join('; ')}`,
          );
        }
        if (metrics.overflowPx > 0) {
          summary.failures.push(
            `${pageFile}@${vp.label}: horizontal overflow ${metrics.overflowPx}px (${metrics.scrollWidth} > ${metrics.innerWidth})`,
          );
        }
        if (metrics.plates.length < 2) {
          summary.failures.push(
            `${pageFile}@${vp.label}: expected >=2 demo plates, got ${metrics.plates.length}`,
          );
        }
        if (seriousOrCritical.length > 0) {
          summary.failures.push(
            `${pageFile}@${vp.label}: axe serious/critical violations: ${JSON.stringify(record.axeSeriousOrCritical)}`,
          );
        }
        for (const he of honestyErrors) {
          summary.failures.push(he);
        }

        tab.off('console', onConsole);
        tab.off('pageerror', onPageError);
        tab.off('response', onResponse);
      }
    }

    // Functional check 1: Method Set digest matches frozen manifest
    await tab.setViewport({ width: 1440, height: 900 });
    await tab.goto(`${baseUrl}/method.html`, { waitUntil: 'networkidle0' });
    await tab.waitForSelector('[data-fact="set.digest"]');
    const renderedSetDigest = await tab.$eval('[data-fact="set.digest"]', (el) =>
      (el.textContent ?? '').trim(),
    );
    const expectedSetDigest = datasetManifest.files['held_out.jsonl'].sha256;
    summary.interactions.methodSetDigest = {
      rendered: renderedSetDigest,
      expected: expectedSetDigest,
      matches: renderedSetDigest === expectedSetDigest,
    };
    if (renderedSetDigest !== expectedSetDigest) {
      summary.failures.push(
        `method.html Set digest mismatch: got ${renderedSetDigest}, expected ${expectedSetDigest}`,
      );
    }

    // Functional check 1b: report.html renders exact resolved_correctly rates from bundle reports
    if (recordedRunsPresent) {
      await tab.goto(`${baseUrl}/report.html`, { waitUntil: 'networkidle0' });
      const renderedRates = {};
      for (const entry of bundlesIndex.subject_models ?? []) {
        const modelId = entry.model_id;
        const rep = subjectReports[modelId];
        const expectedPct = `${(rep.rates.resolved_correctly.rate * 100).toFixed(1)}%`;
        const selector = `[data-fact="rate.resolved_correctly.${modelId}"]`;
        await tab.waitForSelector(selector, { timeout: 5000 });
        const text = await tab.$eval(selector, (el) =>
          (el.textContent ?? '').trim(),
        );
        renderedRates[modelId] = { expectedPct, text };
        if (!text.startsWith(expectedPct)) {
          summary.failures.push(
            `report.html ${modelId} resolved_correctly mismatch: expected prefix ${expectedPct}, got ${text}`,
          );
        }
      }
      summary.interactions.reportRates = renderedRates;
    }

    // Functional check 2: Tickets hydration of all 300 rows + Category filter + Wrong-action filter + Skip link
    await tab.goto(`${baseUrl}/tickets.html`, { waitUntil: 'networkidle0' });
    await tab.waitForSelector('.tt tbody tr');
    await tab.keyboard.press('Tab');
    const firstFocusedHref = await tab.evaluate(
      () => document.activeElement?.getAttribute('href') ?? '',
    );
    const initialRowCount = await tab.$$eval(
      '.tt tbody tr',
      (els) => els.length,
    );
    await tab.click('label[for="cat-line"]');
    const lineRowCount = await tab.$$eval('.tt tbody tr', (els) => els.length);

    let wrongOutcomeRowCount = null;
    let allWrongRowsLinkTrace = null;
    if (recordedRunsPresent) {
      await tab.click('label[for="cat-all"]');
      await tab.click('label[for="out-wrong_action"]');
      const defaultModelId = bundlesIndex.subject_models[0].model_id;
      const expectedWrongCount =
        subjectReports[defaultModelId].rates.wrong_action.numerator;
      wrongOutcomeRowCount = await tab.$$eval(
        '.tt tbody tr',
        (els) => els.length,
      );
      const hrefs = await tab.$$eval('.tt tbody tr a.link-arrow', (els) =>
        els.map((el) => el.getAttribute('href') ?? ''),
      );
      allWrongRowsLinkTrace =
        hrefs.length === wrongOutcomeRowCount &&
        hrefs.every(
          (h) =>
            h.startsWith('trace.html?ticket=T-') &&
            h.includes(`model=${encodeURIComponent(defaultModelId)}`),
        );
      if (wrongOutcomeRowCount !== expectedWrongCount) {
        summary.failures.push(
          `tickets.html Wrong action filter expected ${expectedWrongCount} rows, got ${wrongOutcomeRowCount}`,
        );
      }
      if (!allWrongRowsLinkTrace) {
        summary.failures.push(
          `tickets.html Wrong action rows missing per-model trace.html?ticket=...&model=... links`,
        );
      }
    }

    summary.interactions.ticketsExplorer = {
      firstFocusedHref,
      initialRowCount,
      lineCategoryRowCount: lineRowCount,
      wrongOutcomeRowCount,
      allWrongRowsLinkTrace,
    };
    if (firstFocusedHref !== '#main') {
      summary.failures.push(
        `tickets.html keyboard Tab did not focus #main skip link (got ${firstFocusedHref})`,
      );
    }
    if (initialRowCount !== 300) {
      summary.failures.push(
        `tickets.html expected 300 rows, got ${initialRowCount}`,
      );
    }
    if (lineRowCount !== 30) {
      summary.failures.push(
        `tickets.html expected 30 line-boundary rows, got ${lineRowCount}`,
      );
    }

    // Functional check 3: Trace query ticket + per-model switching + raw-bodies SHA-256 verification (M2, S4)
    await tab.emulateMediaFeatures([
      { name: 'prefers-reduced-motion', value: 'reduce' },
    ]);
    if (recordedRunsPresent) {
      await tab.goto(`${baseUrl}/trace.html?ticket=T-0001&model=Qwen3-14B`, {
        waitUntil: 'networkidle0',
      });
      await tab.waitForSelector('[data-fact="banner.model"]', {
        timeout: 5000,
      });
      const activeModelChip = await tab.$eval(
        '[data-fact="banner.model"]',
        (el) => (el.textContent ?? '').trim(),
      );
      if (activeModelChip !== 'Qwen3-14B') {
        summary.failures.push(
          `trace.html?ticket=T-0001&model=Qwen3-14B expected Qwen3-14B chip, got ${activeModelChip}`,
        );
      }
      const activeSelectorText = await tab.$eval(
        '[aria-label="Walkthrough ticket selector"] .btn-ink',
        (el) => (el.textContent ?? '').trim(),
      );
      if (activeSelectorText !== 'T-0001') {
        summary.failures.push(
          `trace.html?ticket=T-0001&model=Qwen3-14B active ticket button mismatch: got ${activeSelectorText}`,
        );
      }
      const reducedTransition = await tab.evaluate(() => {
        const btn = document.querySelector('.player-btn');
        return btn ? getComputedStyle(btn).transitionDuration : '';
      });
      await tab.click('details.raw summary');
      await tab.waitForSelector('[data-fact="raw.checked"] .raw-item', {
        timeout: 10000,
      });
      const q14BodiesCheck = await tab.$$eval(
        '[data-fact="raw.checked"] .raw-item .raw-head',
        (els) => els.map((el) => el.textContent ?? ''),
      );
      const hasJsonAndSse =
        q14BodiesCheck.some((t) => t.includes('.json')) &&
        q14BodiesCheck.some((t) => t.includes('.sse'));
      const q14AllMatch =
        q14BodiesCheck.length > 0 &&
        hasJsonAndSse &&
        q14BodiesCheck.every((txt) => txt.includes('SHA-256 matches filename'));
      if (!q14AllMatch) {
        summary.failures.push(
          `trace.html Qwen3-14B raw body SHA-256 verification failed: ${JSON.stringify(q14BodiesCheck)}`,
        );
      }

      if (outDir) {
        await tab.screenshot({
          path: resolve(outDir, 'trace-qwen3-14b-desktop.png'),
          fullPage: true,
        });
      }

      // Switch interactively to Mistral-Nemo-Instruct-2407 and verify raw bodies re-hash
      await tab.click('[data-model-switch="Mistral-Nemo-Instruct-2407"]');
      await tab.waitForFunction(
        () =>
          document.querySelector('[data-fact="banner.model"]')?.textContent?.trim() ===
          'Mistral-Nemo-Instruct-2407',
        { timeout: 5000 },
      );
      await tab.waitForSelector('[data-fact="raw.checked"] .raw-item', {
        timeout: 10000,
      });
      const nemoBodiesCheck = await tab.$$eval(
        '[data-fact="raw.checked"] .raw-item .raw-head',
        (els) => els.map((el) => el.textContent ?? ''),
      );
      const nemoAllMatch =
        nemoBodiesCheck.length > 0 &&
        nemoBodiesCheck.every((txt) => txt.includes('SHA-256 matches filename'));
      if (!nemoAllMatch) {
        summary.failures.push(
          `trace.html Mistral-Nemo-Instruct-2407 raw body SHA-256 verification failed`,
        );
      }

      // Also verify ?model=walkthrough renders Example banner cleanly
      await tab.goto(`${baseUrl}/trace.html?ticket=T-0001&model=walkthrough`, {
        waitUntil: 'networkidle0',
      });
      await tab.waitForSelector('[data-fact="banner.example"]', {
        timeout: 5000,
      });
      await tab.click('details.raw summary');
      await tab.waitForSelector('[data-fact="raw.checked"] .raw-item', {
        timeout: 10000,
      });
      const wtBodiesCheck = await tab.$$eval(
        '[data-fact="raw.checked"] .raw-item .raw-head',
        (els) => els.map((el) => el.textContent ?? ''),
      );
      const wtAllMatch =
        wtBodiesCheck.length > 0 &&
        wtBodiesCheck.every((txt) => txt.includes('SHA-256 matches filename'));
      if (!wtAllMatch) {
        summary.failures.push(
          `trace.html walkthrough raw body SHA-256 verification failed`,
        );
      }

      summary.interactions.traceViewer = {
        activeModelChip,
        activeSelectorText,
        reducedMotionTransitionDuration: reducedTransition,
        checkedQwen14bBodyFiles: q14BodiesCheck.length,
        checkedMistralNemoBodyFiles: nemoBodiesCheck.length,
        checkedWalkthroughBodyFiles: wtBodiesCheck.length,
        allDigestsMatch: q14AllMatch && nemoAllMatch && wtAllMatch,
      };
    } else {
      await tab.goto(`${baseUrl}/trace.html?ticket=T-0001`, {
        waitUntil: 'networkidle0',
      });
      await tab.waitForSelector('[data-fact="banner.example"]');
      const activeSelectorText = await tab.$eval(
        '[aria-label="Walkthrough ticket selector"] .btn-ink',
        (el) => (el.textContent ?? '').trim(),
      );
      if (activeSelectorText !== 'T-0001') {
        summary.failures.push(
          `trace.html?ticket=T-0001 active button mismatch: got ${activeSelectorText}`,
        );
      }
      const reducedTransition = await tab.evaluate(() => {
        const btn = document.querySelector('.player-btn');
        return btn ? getComputedStyle(btn).transitionDuration : '';
      });
      await tab.click('details.raw summary');
      await tab.waitForSelector('[data-fact="raw.checked"] .raw-item', {
        timeout: 10000,
      });
      const rawBodiesCheck = await tab.$$eval(
        '[data-fact="raw.checked"] .raw-item .raw-head',
        (els) => els.map((el) => el.textContent ?? ''),
      );
      const allMatch =
        rawBodiesCheck.length > 0 &&
        rawBodiesCheck.every((txt) => txt.includes('SHA-256 matches filename'));
      summary.interactions.traceViewer = {
        activeSelectorText,
        reducedMotionTransitionDuration: reducedTransition,
        checkedBodyFiles: rawBodiesCheck.length,
        allDigestsMatch: allMatch,
      };
      if (!allMatch) {
        summary.failures.push(
          `trace.html raw body SHA-256 verification failed: ${JSON.stringify(rawBodiesCheck)}`,
        );
      }
    }

    await tab.close();

    // Check 4: Serial Lighthouse mobile pass reusing the single headless Chrome instance (S9)
    const wsPort = Number(new URL(browser.wsEndpoint()).port);
    const lhResult = await lighthouse(`${baseUrl}/report.html`, {
      port: wsPort,
      output: 'json',
      logLevel: 'error',
      onlyCategories: ['performance', 'accessibility', 'best-practices'],
    });
    const cats = lhResult?.lhr?.categories ?? {};
    const perfScore = cats.performance?.score ?? 0;
    const a11yScore = cats.accessibility?.score ?? 0;
    const bpScore = cats['best-practices']?.score ?? 0;
    summary.lighthouseMobile = {
      url: `${baseUrl}/report.html`,
      performance: perfScore,
      accessibility: a11yScore,
      bestPractices: bpScore,
    };
    if (a11yScore < 0.95) {
      summary.failures.push(
        `Lighthouse mobile accessibility score ${a11yScore} < 0.95`,
      );
    }
    if (perfScore < 0.85) {
      summary.failures.push(
        `Lighthouse mobile performance score ${perfScore} < 0.85`,
      );
    }
  } finally {
    await browser.close();
    server.close();
  }

  if (outDir) {
    writeFileSync(
      resolve(outDir, 'verify-ui-receipt.json'),
      `${JSON.stringify(summary, null, 2)}\n`,
      'utf8',
    );
  }

  process.stdout.write(`${JSON.stringify(summary, null, 2)}\n`);
  if (summary.failures.length > 0) {
    process.exit(1);
  }
}

run().catch((err) => {
  process.stderr.write(`${String(err?.stack ?? err)}\n`);
  process.exit(1);
});
