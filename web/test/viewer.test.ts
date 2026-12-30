import { createHash } from 'node:crypto';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { resolveTraceTarget } from '../src/assemble-dataset.ts';
import {
  extractExpectedDigest,
  formatMoney,
  formatPercent,
  formatSignedPoints,
  outcomeCellClass,
  outcomeLabel,
  sha256Hex,
  shortDigest,
  verifyRawBodyBytes,
} from '../src/format.ts';
import { fetchAndVerifyViewerDataset } from '../src/load-dataset.ts';
import {
  injectPrerenderedMarkup,
  renderNode,
  renderScreens,
} from '../src/prerender-entry.tsx';
import type { ViewerDataset } from '../src/types.ts';

const rootDir = fileURLToPath(new URL('../..', import.meta.url));

function sha256File(relPath: string): string {
  return createHash('sha256')
    .update(readFileSync(resolve(rootDir, relPath)))
    .digest('hex');
}

function gitBlobSha1(bytes: Buffer): string {
  return createHash('sha1')
    .update(Buffer.from(`blob ${bytes.byteLength}\0`, 'utf8'))
    .update(bytes)
    .digest('hex');
}

function makeRepoFetch(overrides: Record<string, Uint8Array | string> = {}) {
  return (async (input: RequestInfo | URL): Promise<Response> => {
    const rawUrl = typeof input === 'string' ? input : input.toString();
    const rel = rawUrl.replace(/^\.\//, '').replace(/^\//, '');
    if (rel in overrides) {
      const val = overrides[rel];
      const rawBytes =
        typeof val === 'string' ? new TextEncoder().encode(val) : val;
      const ab = new ArrayBuffer(rawBytes.byteLength);
      new Uint8Array(ab).set(rawBytes);
      return new Response(ab, { status: 200 });
    }
    const mapped =
      rel === 'data/tickets-manifest.json' ? 'data/tickets/manifest.json' : rel;
    const abs = resolve(rootDir, mapped);
    if (!abs.startsWith(rootDir) || !existsSync(abs)) {
      return new Response('Not found', { status: 404 });
    }
    return new Response(readFileSync(abs), { status: 200 });
  }) as typeof fetch;
}

function defaultPins() {
  return {
    bundlesIndexSha256: sha256File('bundles/latest.json'),
    comparisonSha256: sha256File('comparisons/latest.json'),
    datasetManifestSha256: sha256File('data/tickets/manifest.json'),
  };
}

function stripHtmlTags(html: string): string {
  return html
    .replace(/<blockquote class="msg">[\s\S]*?<\/blockquote>/g, ' ')
    .replace(/<td class="ask">[\s\S]*?<\/td>/g, ' ')
    .replace(/<p class="card-ask">[\s\S]*?<\/p>/g, ' ')
    .replace(/<pre class="code[^"]*">[\s\S]*?<\/pre>/g, ' ')
    .replace(/<dd data-untrusted-model-text="true">[\s\S]*?<\/dd>/g, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&ldquo;|&rdquo;|&quot;/g, '"')
    .replace(/&apos;|&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>');
}

describe('viewer formatters, manifest-backed loader, SSR honesty, and XSS guards', () => {
  it('formats cents and percentage differences accurately', () => {
    expect(formatMoney(0)).toBe('$0.00');
    expect(formatMoney(49999)).toBe('$499.99');
    expect(formatMoney(50000)).toBe('$500.00');
    expect(formatMoney(50001)).toBe('$500.01');
    expect(formatMoney(125000)).toBe('$1,250.00');
    expect(formatPercent(0.5)).toBe('50.0%');
    expect(formatSignedPoints(0.025)).toBe('+2.5 pp');
    expect(formatSignedPoints(-0.04)).toBe('-4.0 pp');
  });

  it('extracts expected SHA-256 stems and computes WebCrypto SHA-256', async () => {
    const sha =
      '6ec621cd235b4a43adf7531314d2231c3b3480c989090ae6ea1e1c321a109918';
    expect(extractExpectedDigest(`bodies/${sha}.json`)).toBe(sha);
    expect(extractExpectedDigest(`bodies/${sha}.sse`)).toBe(sha);
    expect(shortDigest(sha)).toBe('6ec621cd235b…1a109918');

    const bytes = new TextEncoder().encode('abc');
    const hex = await sha256Hex(bytes);
    expect(hex).toBe(
      'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
    );
  });

  it('maps ticket score outcomes (including "correct") to wall cell classes and labels', () => {
    expect(outcomeCellClass(undefined)).toBe('cell');
    expect(outcomeLabel('correct')).toBe('Correct');
    expect(outcomeLabel('resolved_correctly')).toBe('Correct');
    expect(
      outcomeCellClass({
        outcome: 'correct',
        resolved_correctly: true,
        ended_in_escalate: false,
        escalation_allowed: false,
        wrong_action: false,
        would_post_unattended: false,
        would_wait_for_person: false,
        wrong_action_codes: [],
        not_run_reason: null,
      }),
    ).toBe('cell cell-correct');
    expect(
      outcomeCellClass({
        outcome: 'wrong_action',
        ended_in_escalate: false,
        escalation_allowed: false,
        wrong_action: true,
        would_post_unattended: true,
        would_wait_for_person: false,
        wrong_action_codes: ['W1'],
        not_run_reason: null,
      }),
    ).toBe('cell cell-wrong-auto');
  });

  it('verifies recorded bundles end-to-end, resolves all 300x3 traces, and rejects tampering (M1)', async () => {
    const pins = defaultPins();
    const dataset = await fetchAndVerifyViewerDataset({
      fetchFn: makeRepoFetch(),
      subtleImpl: globalThis.crypto.subtle,
      pins,
    });
    expect(dataset.browser_verified).toBe(true);
    expect(dataset.recorded_runs_present).toBe(true);
    expect(dataset.comparison.recorded).toBe(true);
    expect(dataset.tickets.length).toBe(300);
    expect(Object.keys(dataset.tickets_full_by_id).length).toBe(300);
    expect(dataset.comparison.pairs.length).toBe(3);
    expect(dataset.bootstrap_resamples).toBe(10000);

    for (const run of dataset.model_runs) {
      expect(run.recorded).toBe(true);
      expect(run.schema).toBe('field.recorded-run.v1');
      expect(Object.keys(run.traces_by_ticket).length).toBe(300);
      expect(Object.keys(run.scores_full_by_ticket).length).toBe(300);
    }

    // Per-model trace resolution across featured and non-featured tickets + walkthrough fallback
    for (const modelId of [
      'Qwen3-8B',
      'Mistral-Nemo-Instruct-2407',
      'Qwen3-14B',
    ]) {
      const target = resolveTraceTarget(dataset, 'T-0251', modelId);
      expect(target.ticketId).toBe('T-0251');
      expect(target.sourceKey).toBe(modelId);
      expect(target.isExample).toBe(false);
      expect(target.detail.trace.steps.length).toBeGreaterThan(0);
    }
    const wtFeatured = resolveTraceTarget(dataset, 'T-0142', 'walkthrough');
    expect(wtFeatured.isExample).toBe(true);
    expect(wtFeatured.sourceKey).toBe('walkthrough');

    // Non-featured ticket with sourceKey='walkthrough' falls back to recorded model trace
    const wtNonFeatured = resolveTraceTarget(dataset, 'T-0251', 'walkthrough');
    expect(wtNonFeatured.isExample).toBe(false);
    expect(wtNonFeatured.sourceKey).toBe('Qwen3-8B');

    // 1. Tampered bundles/latest.json rejected against build-pinned SHA-256
    const rawLatest = JSON.parse(
      readFileSync(resolve(rootDir, 'bundles/latest.json'), 'utf8'),
    );
    rawLatest.recorded_runs_present = false;
    await expect(
      fetchAndVerifyViewerDataset({
        fetchFn: makeRepoFetch({
          'bundles/latest.json': JSON.stringify(rawLatest),
        }),
        subtleImpl: globalThis.crypto.subtle,
        pins,
      }),
    ).rejects.toThrow(/bundles\/latest\.json SHA-256 mismatch/);

    // 2. Tampered comparisons/latest.json rejected
    await expect(
      fetchAndVerifyViewerDataset({
        fetchFn: makeRepoFetch({
          'comparisons/latest.json': '{"recorded":false}',
        }),
        subtleImpl: globalThis.crypto.subtle,
        pins,
      }),
    ).rejects.toThrow(/comparisons\/latest\.json SHA-256 mismatch/);

    // 3. Tampered subject manifest rejected
    const subj0 = rawLatest.subject_models[0];
    const m0 = JSON.parse(
      readFileSync(resolve(rootDir, subj0.manifest_path), 'utf8'),
    );
    m0.labels.recorded = false;
    const m0Bytes = new TextEncoder().encode(JSON.stringify(m0));
    const r0 = JSON.parse(
      readFileSync(resolve(rootDir, subj0.release_path), 'utf8'),
    );
    r0.manifest.bytes = m0Bytes.byteLength;
    await expect(
      fetchAndVerifyViewerDataset({
        fetchFn: makeRepoFetch({
          [subj0.manifest_path]: m0Bytes,
          [subj0.release_path]: JSON.stringify(r0),
        }),
        subtleImpl: globalThis.crypto.subtle,
        pins,
      }),
    ).rejects.toThrow(/Bundle manifest SHA-256 mismatch/);

    // 4. Tampered manifest-listed report/<sha>.json rejected
    const rawIdx0 = JSON.parse(
      readFileSync(
        resolve(rootDir, subj0.bundle_dir, m0.evaluation.raw.file),
        'utf8',
      ),
    );
    const reportRel = `${subj0.bundle_dir}/${rawIdx0.report.file}`;
    const reportBytes = Buffer.from(readFileSync(resolve(rootDir, reportRel)));
    reportBytes[reportBytes.length - 3] ^= 0x01;
    await expect(
      fetchAndVerifyViewerDataset({
        fetchFn: makeRepoFetch({
          [reportRel]: new Uint8Array(reportBytes),
        }),
        subtleImpl: globalThis.crypto.subtle,
        pins,
      }),
    ).rejects.toThrow(/SHA-256 mismatch/);

    // 5. Missing crypto.subtle marks browser_verified = false (S5)
    const unverifiedDs = await fetchAndVerifyViewerDataset({
      fetchFn: makeRepoFetch(),
      subtleImpl: undefined,
      pins,
    });
    expect(unverifiedDs.browser_verified).toBe(false);
  });

  it('fails closed in verifyRawBodyBytes on recorded .json/.sse and walkthrough bodies (S4)', async () => {
    const dataset = await fetchAndVerifyViewerDataset({
      fetchFn: makeRepoFetch(),
      subtleImpl: globalThis.crypto.subtle,
      pins: defaultPins(),
    });
    const q14Target = resolveTraceTarget(dataset, 'T-0001', 'Qwen3-14B');
    const step0 = q14Target.detail.trace.steps[0];
    const reqFile = step0.request_body.file;
    const sseFile = step0.response_body?.file;
    expect(sseFile).toBeTruthy();

    for (const relFile of [reqFile, sseFile!]) {
      const realBytes = new Uint8Array(
        readFileSync(resolve(rootDir, q14Target.bundleDir, relFile)),
      );
      const okRes = await verifyRawBodyBytes({
        relFile,
        bytes: realBytes,
        manifestFiles: q14Target.manifestFiles,
        subtleImpl: globalThis.crypto.subtle,
      });
      expect(okRes.matches).toBe(true);
      expect(okRes.verifiedBySubtle).toBe(true);
      expect(okRes.preview).not.toBeNull();
    }

    // Flipped byte -> matches: false AND preview withheld (null)!
    const realReqBytes = new Uint8Array(
      readFileSync(resolve(rootDir, q14Target.bundleDir, reqFile)),
    );
    const corrupted = new Uint8Array(realReqBytes);
    corrupted[0] ^= 0xff;
    const badRes = await verifyRawBodyBytes({
      relFile: reqFile,
      bytes: corrupted,
      manifestFiles: q14Target.manifestFiles,
      subtleImpl: globalThis.crypto.subtle,
    });
    expect(badRes.matches).toBe(false);
    expect(badRes.preview).toBeNull();

    // Missing WebCrypto -> verifiedBySubtle: false AND preview withheld!
    const noSubtleRes = await verifyRawBodyBytes({
      relFile: reqFile,
      bytes: realReqBytes,
      manifestFiles: q14Target.manifestFiles,
      subtleImpl: undefined,
    });
    expect(noSubtleRes.verifiedBySubtle).toBe(false);
    expect(noSubtleRes.matches).toBe(false);
    expect(noSubtleRes.preview).toBeNull();

    // Unlisted or malformed path rejected!
    await expect(
      verifyRawBodyBytes({
        relFile: `bodies/${'0'.repeat(64)}.json`,
        bytes: realReqBytes,
        manifestFiles: q14Target.manifestFiles,
        subtleImpl: globalThis.crypto.subtle,
      }),
    ).rejects.toThrow(/not listed in bundle manifest/);
    await expect(
      verifyRawBodyBytes({
        relFile: '../manifest.json',
        bytes: realReqBytes,
        manifestFiles: q14Target.manifestFiles,
        subtleImpl: globalThis.crypto.subtle,
      }),
    ).rejects.toThrow(/Invalid raw body path/);
  });

  it('prerenders all recorded screens without stale placeholders and preserves $-pattern safety (M2, M3, M5, M6)', async () => {
    const pins = defaultPins();
    const dataset = await fetchAndVerifyViewerDataset({
      fetchFn: makeRepoFetch(),
      subtleImpl: globalThis.crypto.subtle,
      pins,
    });
    const screens = renderScreens(dataset);

    const expectedPages = [
      'index.html',
      'report.html',
      'tickets.html',
      'trace.html',
      'method.html',
      ...dataset.walkthrough.featured_ticket_ids.map((id) => `trace-${id}.html`),
    ];
    for (const page of expectedPages) {
      expect(screens[page], `missing screen ${page}`).toBeDefined();
      const html = screens[page].markup;
      expect(html).toContain('<main id="main"');
      expect(html.split('Demo · fictional client').length - 1).toBeGreaterThanOrEqual(
        2,
      );
      expect(html).toContain('Synthetic data');

      const visible = stripHtmlTags(html).toLowerCase();
      expect(visible).not.toMatch(/\bverified\b/);
      expect(visible).not.toMatch(/\blive\b/);
      expect(visible).not.toContain('to be measured');
      expect(visible).not.toContain('not run yet');
      expect(visible).not.toMatch(/\bmeasured\b/);
      expect(
        visible
          .replaceAll('field-kit recorded verify', '')
          .replaceAll('field.recorded-run.v1', ''),
      ).not.toMatch(/\brecorded\b/);
    }

    // M3: index.html matches report.html
    expect(screens['index.html'].markup).toBe(screens['report.html'].markup);

    // M6: report.html renders all 3 recorded rates, splits, and paired differences
    const repHtml = screens['report.html'].markup;
    expect(repHtml).toContain('Replay complete');
    expect(repHtml).toContain('4-bit Q4_K_M GGUF · 3/3 completed (300/300)');
    expect(repHtml).not.toContain('all 3 fit');
    expect(repHtml).toContain('40.0%');
    expect(repHtml).toContain('34.0%');
    expect(repHtml).toContain('75.3%');
    expect(repHtml).toContain('data-fact="comparison.pairs"');
    expect(repHtml).toContain('-35.3 pp');
    expect(repHtml).toContain('-41.3 pp');

    // tickets.html links all 300 rows to trace.html?ticket=...&model=...
    const ticketsHtml = screens['tickets.html'].markup;
    expect(ticketsHtml).toContain('trace.html?ticket=T-0001&amp;model=Qwen3-8B');
    expect(ticketsHtml).toContain('trace.html?ticket=T-0300&amp;model=Qwen3-8B');

    // M2: Each trace-<id>.html prerenders the default recorded model trace with real timing
    for (const tid of dataset.walkthrough.featured_ticket_ids) {
      const traceHtml = screens[`trace-${tid}.html`].markup;
      expect(screens[`trace-${tid}.html`].prerenderedTicketId).toBe(tid);
      expect(screens[`trace-${tid}.html`].prerenderedModel).toBe('Qwen3-8B');
      expect(traceHtml).not.toContain('Example · not a model run');
      expect(traceHtml).toContain('Model turn');
      expect(traceHtml).toContain('data-fact="meas.ttft"');
      expect(traceHtml).toContain('data-fact="meas.active_seconds"');
    }

    // M5: injectPrerenderedMarkup preserves literal $`, $', $&, and $$ without template splicing!
    const template =
      '<!doctype html><html><head><title>T</title></head><body><div id="app"></div><script type="module" src="./entry.js"></script></body></html>';
    const hostileText = renderNode('Price $500 $$100 $` $\' $& end');
    const injected = injectPrerenderedMarkup({
      templateHtml: template,
      markup: `<main id="main">${hostileText}</main>`,
      pins,
      prerenderedTicketId: 'T-0142',
      prerenderedModel: 'Qwen3-8B',
    });
    expect(injected).toContain("Price $500 $$100 $` $' $&amp; end");
    expect(injected.split('<!doctype html>').length - 1).toBe(1);
    expect(injected.split('<script type="module"').length - 1).toBe(1);
    expect(injected).toContain('data-prerendered-ticket="T-0142"');
    expect(injected).toContain('data-prerendered-model="Qwen3-8B"');
  });

  it('preserves pre-replay "to be measured" honesty when recorded_runs_present is false', async () => {
    const dataset = await fetchAndVerifyViewerDataset({
      fetchFn: makeRepoFetch(),
      subtleImpl: globalThis.crypto.subtle,
      pins: defaultPins(),
    });
    const preReplayDataset: ViewerDataset = {
      ...dataset,
      recorded_runs_present: false,
      model_runs: dataset.model_runs.map((r) => ({
        ...r,
        schema: 'field.example-run.v1',
        recorded: false,
        recorded_at: null,
        not_run_reason: `Pre-replay example bundle for ${r.model_id}; not yet executed on one 12 GB RTX 5070.`,
        aggregates: { ...r.aggregates, not_run: 300 },
      })),
      comparison: {
        ...dataset.comparison,
        recorded: false,
        example: true,
        pairs: dataset.comparison.pairs.map((p) => ({
          ...p,
          comparable: false,
          metrics: null,
          reason: 'Awaiting execution on one 12 GB RTX 5070.',
        })),
      },
    };

    const preScreens = renderScreens(preReplayDataset);
    expect(preScreens['report.html'].markup).toContain('Not run yet');
    expect(preScreens['report.html'].markup).toContain('to be measured');
    expect(preScreens['report.html'].markup).toContain(
      'Pre-replay example bundle for Qwen3-8B; not yet executed on one 12 GB RTX 5070.',
    );
    expect(preScreens['trace-T-0142.html'].markup).toContain(
      'Example · not a model run',
    );
    expect(preScreens['trace-T-0142.html'].markup).toContain(
      'Agent turn (scripted)',
    );
    expect(preScreens['trace-T-0142.html'].markup).toContain(
      'not applicable · example',
    );
  });

  it('forbids dangerouslySetInnerHTML and innerHTML outside chrome.tsx across web/src (M4)', () => {
    function walkFiles(dir: string): string[] {
      const out: string[] = [];
      for (const name of readdirSync(dir)) {
        const p = resolve(dir, name);
        if (statSync(p).isDirectory()) {
          out.push(...walkFiles(p));
        } else if (p.endsWith('.ts') || p.endsWith('.tsx')) {
          out.push(p);
        }
      }
      return out;
    }

    const srcDir = resolve(rootDir, 'web/src');
    for (const file of walkFiles(srcDir)) {
      const rel = relative(rootDir, file).replaceAll('\\', '/');
      if (rel === 'web/src/chrome.tsx' || rel === 'web/src/prerender-entry.tsx') {
        continue;
      }
      const src = readFileSync(file, 'utf8');
      expect(src, `${rel} must not use dangerouslySetInnerHTML`).not.toContain(
        'dangerouslySetInnerHTML',
      );
      expect(src, `${rel} must not use innerHTML`).not.toMatch(/\.innerHTML\b/);
      expect(src, `${rel} must not use insertAdjacentHTML`).not.toContain(
        'insertAdjacentHTML',
      );
    }
  });

  it('pins @field-kit/design to field-kit 4c93048830f0 with SHA-256 and git blob OIDs (S1)', () => {
    const vendored = JSON.parse(
      readFileSync(
        resolve(rootDir, 'web/vendor/field-kit-design/VENDORED.json'),
        'utf8',
      ),
    );
    expect(vendored.package).toBe('@field-kit/design');
    expect(vendored.commit).toBe('4c93048830f04846f525746f1b6e765e60431bca');
    const entries = vendored.entries as Array<{
      path: string;
      sha256: string;
      git_blob_sha1: string;
      origin: string;
      upstream_git_blob_sha1?: string;
    }>;
    expect(entries.length).toBe(54);
    let exactUpstreamCount = 0;
    for (const entry of entries) {
      const bytes = readFileSync(resolve(rootDir, entry.path));
      const actualSha = createHash('sha256').update(bytes).digest('hex');
      expect(actualSha).toBe(entry.sha256);
      expect(gitBlobSha1(bytes)).toBe(entry.git_blob_sha1);
      if (entry.origin === 'upstream_exact') {
        expect(entry.upstream_git_blob_sha1).toBe(entry.git_blob_sha1);
        exactUpstreamCount += 1;
      }
    }
    expect(exactUpstreamCount).toBe(35);
  });
});
