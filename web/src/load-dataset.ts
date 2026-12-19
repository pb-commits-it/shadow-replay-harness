import {
  assembleViewerDataset,
  type BundleIndexEntry,
  type BundlesIndexDoc,
  type RawBundleManifest,
  type RawDatasetManifest,
  type RawMethodSpecDoc,
  type RawPolicyDoc,
  type RawScoreItem,
  type RawTicketLabel,
  type RawTicketRecord,
  type VerifiedSubjectBundleInput,
  type VerifiedWalkthroughBundleInput,
} from './assemble-dataset.ts';
import { sha256Hex } from './format.ts';
import type {
  ComparisonSummary,
  ManifestFileMeta,
  ModelRunSummary,
  TraceStep,
  TraceToolEvent,
  ViewerDataset,
} from './types.ts';

declare const __PINNED_BUNDLES_INDEX_SHA256__: string | undefined;
declare const __PINNED_COMPARISON_SHA256__: string | undefined;
declare const __PINNED_DATASET_MANIFEST_SHA256__: string | undefined;

interface ReleaseDoc {
  schema: string;
  manifest: {
    bytes: number;
    path: string;
    sha256: string;
  };
  files: Array<{
    bytes: number;
    path: string;
    sha256: string;
  }>;
}

interface RawBundleIndexDoc {
  schema: string;
  method: string;
  policy: { file: string };
  method_spec?: { file: string };
  commitments?: { file: string };
  tickets: { file: string };
  labels: { file: string };
  traces: { file: string };
  scores: { file: string };
  report: { file: string };
}

export interface LoadDatasetOptions {
  fetchFn?: typeof fetch;
  subtleImpl?: SubtleCrypto | undefined;
  pins?: {
    bundlesIndexSha256: string;
    comparisonSha256: string;
    datasetManifestSha256: string;
  };
}

function readMetaContent(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const el = document.querySelector(`meta[name="${name}"]`);
  return el?.getAttribute('content') ?? null;
}

function resolveTrustRootPins(
  explicitPins?: LoadDatasetOptions['pins'],
): NonNullable<LoadDatasetOptions['pins']> {
  if (explicitPins) return explicitPins;

  const bundlesIndexSha256 =
    readMetaContent('srh-bundles-index-sha256') ??
    (typeof __PINNED_BUNDLES_INDEX_SHA256__ !== 'undefined'
      ? __PINNED_BUNDLES_INDEX_SHA256__
      : undefined);
  const comparisonSha256 =
    readMetaContent('srh-comparison-sha256') ??
    (typeof __PINNED_COMPARISON_SHA256__ !== 'undefined'
      ? __PINNED_COMPARISON_SHA256__
      : undefined);
  const datasetManifestSha256 =
    readMetaContent('srh-tickets-manifest-sha256') ??
    (typeof __PINNED_DATASET_MANIFEST_SHA256__ !== 'undefined'
      ? __PINNED_DATASET_MANIFEST_SHA256__
      : undefined);

  if (!bundlesIndexSha256 || !comparisonSha256 || !datasetManifestSha256) {
    throw new Error('Missing build-time SHA-256 trust-root pins');
  }
  return {
    bundlesIndexSha256,
    comparisonSha256,
    datasetManifestSha256,
  };
}

async function fetchBytes(
  url: string,
  fetchFn: typeof fetch,
): Promise<Uint8Array> {
  const res = await fetchFn(url);
  if (!res.ok) {
    throw new Error(`Failed to fetch ${url}: HTTP ${res.status}`);
  }
  return new Uint8Array(await res.arrayBuffer());
}

function decodeJson<T>(bytes: Uint8Array): T {
  return JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)) as T;
}

export async function fetchAndVerifyViewerDataset(
  options: LoadDatasetOptions = {},
): Promise<ViewerDataset> {
  const fetchFn = options.fetchFn ?? globalThis.fetch.bind(globalThis);
  const subtle =
    'subtleImpl' in options ? options.subtleImpl : globalThis.crypto?.subtle;
  const pins = resolveTrustRootPins(options.pins);

  const indexBytes = await fetchBytes('bundles/latest.json', fetchFn);
  if (subtle) {
    const computedIndexSha = await sha256Hex(indexBytes, subtle);
    if (computedIndexSha !== pins.bundlesIndexSha256) {
      throw new Error(
        `bundles/latest.json SHA-256 mismatch: expected ${pins.bundlesIndexSha256}, got ${computedIndexSha}`,
      );
    }
  }
  const bundlesIndex = decodeJson<BundlesIndexDoc>(indexBytes);
  if (bundlesIndex.schema !== 'support.bundles-index.v1') {
    throw new Error('Invalid bundles/latest.json schema');
  }

  const compBytes = await fetchBytes(bundlesIndex.comparison.path, fetchFn);
  if (subtle) {
    const computedCompSha = await sha256Hex(compBytes, subtle);
    if (
      computedCompSha !== bundlesIndex.comparison.sha256 ||
      computedCompSha !== pins.comparisonSha256
    ) {
      throw new Error(
        `comparisons/latest.json SHA-256 mismatch: got ${computedCompSha}`,
      );
    }
  }
  const comparison = decodeJson<
    ComparisonSummary & {
      models?: Array<{
        model_id: string;
        bundle_sha256: string;
        not_run_reason: string | null;
        status: string;
      }>;
    }
  >(compBytes);

  const verifiedJsonBySha = new Map<string, Promise<unknown>>();

  function readManifestListedJson<T>(
    bundleDir: string,
    filesByPath: Map<string, ManifestFileMeta>,
    relPath: string,
  ): Promise<T> {
    const meta = filesByPath.get(relPath);
    if (!meta) {
      return Promise.reject(
        new Error(
          `Refusing to read unlisted file ${relPath} in ${bundleDir}`,
        ),
      );
    }
    const existing = verifiedJsonBySha.get(meta.sha256);
    if (existing) {
      return existing as Promise<T>;
    }
    const promise = (async () => {
      const bytes = await fetchBytes(`${bundleDir}/${relPath}`, fetchFn);
      if (bytes.byteLength !== meta.bytes) {
        throw new Error(
          `Byte-length mismatch for ${bundleDir}/${relPath}: expected ${meta.bytes}, got ${bytes.byteLength}`,
        );
      }
      if (subtle) {
        const computedSha = await sha256Hex(bytes, subtle);
        if (computedSha !== meta.sha256) {
          throw new Error(
            `SHA-256 mismatch for ${bundleDir}/${relPath}: expected ${meta.sha256}, got ${computedSha}`,
          );
        }
      }
      return decodeJson<T>(bytes);
    })();
    verifiedJsonBySha.set(meta.sha256, promise);
    return promise;
  }

  async function loadVerifiedBundleManifest(
    entry: BundleIndexEntry,
  ): Promise<{
    manifest: RawBundleManifest;
    filesByPath: Map<string, ManifestFileMeta>;
    rawIndex: RawBundleIndexDoc;
  }> {
    const [manifestBytes, releaseBytes] = await Promise.all([
      fetchBytes(entry.manifest_path, fetchFn),
      fetchBytes(entry.release_path, fetchFn),
    ]);
    const releaseDoc = decodeJson<ReleaseDoc>(releaseBytes);
    if (releaseDoc.manifest.bytes !== manifestBytes.byteLength) {
      throw new Error(
        `Release manifest byte-length mismatch at ${entry.release_path}`,
      );
    }
    if (subtle) {
      const manifestSha = await sha256Hex(manifestBytes, subtle);
      if (manifestSha !== entry.manifest_sha256) {
        throw new Error(
          `Bundle manifest SHA-256 mismatch at ${entry.manifest_path}`,
        );
      }
      if (releaseDoc.manifest.sha256 !== manifestSha) {
        throw new Error(
          `Bundle release.json manifest SHA-256 mismatch at ${entry.release_path}`,
        );
      }
    }

    const manifest = decodeJson<RawBundleManifest>(manifestBytes);
    const filesByPath = new Map<string, ManifestFileMeta>();
    for (const f of manifest.files) {
      filesByPath.set(f.path, f);
    }
    if (releaseDoc.files.length !== manifest.files.length) {
      throw new Error(`release.json files count mismatch in ${entry.bundle_dir}`);
    }
    for (const rf of releaseDoc.files) {
      const mf = filesByPath.get(rf.path);
      if (!mf || mf.sha256 !== rf.sha256 || mf.bytes !== rf.bytes) {
        throw new Error(
          `release.json file entry mismatch for ${rf.path} in ${entry.bundle_dir}`,
        );
      }
    }

    const rawIndex = await readManifestListedJson<RawBundleIndexDoc>(
      entry.bundle_dir,
      filesByPath,
      manifest.evaluation.raw.file,
    );
    return { manifest, filesByPath, rawIndex };
  }

  const [subjectLoaded, walkthroughLoaded, dsManifestBytes] = await Promise.all(
    [
      Promise.all(
        bundlesIndex.subject_models.map(async (entry) => ({
          entry,
          ...(await loadVerifiedBundleManifest(entry)),
        })),
      ),
      loadVerifiedBundleManifest(bundlesIndex.walkthrough),
      fetchBytes('data/tickets-manifest.json', fetchFn),
    ],
  );

  const wtRawIndex = walkthroughLoaded.rawIndex;
  const specRef = wtRawIndex.method_spec ?? wtRawIndex.commitments;
  if (!specRef) {
    throw new Error('Walkthrough raw_index missing method_spec reference');
  }

  const [policyDoc, methodSpec, ticketsDoc, labelsDoc, wtTracesDoc, wtScoresDoc] =
    await Promise.all([
      readManifestListedJson<RawPolicyDoc>(
        bundlesIndex.walkthrough.bundle_dir,
        walkthroughLoaded.filesByPath,
        wtRawIndex.policy.file,
      ),
      readManifestListedJson<RawMethodSpecDoc>(
        bundlesIndex.walkthrough.bundle_dir,
        walkthroughLoaded.filesByPath,
        specRef.file,
      ),
      readManifestListedJson<{ items: RawTicketRecord[] }>(
        bundlesIndex.walkthrough.bundle_dir,
        walkthroughLoaded.filesByPath,
        wtRawIndex.tickets.file,
      ),
      readManifestListedJson<{ items: RawTicketLabel[] }>(
        bundlesIndex.walkthrough.bundle_dir,
        walkthroughLoaded.filesByPath,
        wtRawIndex.labels.file,
      ),
      readManifestListedJson<{
        items: Array<{
          ticket_id: string;
          status: string;
          final_assistant_text: string;
          steps: TraceStep[];
          tool_events: TraceToolEvent[];
          body_refs: Array<{ file: string }>;
        }>;
      }>(
        bundlesIndex.walkthrough.bundle_dir,
        walkthroughLoaded.filesByPath,
        wtRawIndex.traces.file,
      ),
      readManifestListedJson<{ items: RawScoreItem[] }>(
        bundlesIndex.walkthrough.bundle_dir,
        walkthroughLoaded.filesByPath,
        wtRawIndex.scores.file,
      ),
    ]);

  if (subtle) {
    const computedDsManifestSha = await sha256Hex(dsManifestBytes, subtle);
    if (
      computedDsManifestSha !== methodSpec.dataset.manifest_sha256 ||
      computedDsManifestSha !== pins.datasetManifestSha256
    ) {
      throw new Error(
        `data/tickets-manifest.json SHA-256 mismatch: got ${computedDsManifestSha}`,
      );
    }
  }
  const datasetManifest = decodeJson<RawDatasetManifest>(dsManifestBytes);

  const subjectBundles: VerifiedSubjectBundleInput[] = await Promise.all(
    subjectLoaded.map(async ({ entry, manifest, filesByPath, rawIndex }) => {
      const [scoresDoc, reportDoc] = await Promise.all([
        readManifestListedJson<{ items: RawScoreItem[] }>(
          entry.bundle_dir,
          filesByPath,
          rawIndex.scores.file,
        ),
        readManifestListedJson<ModelRunSummary['report']>(
          entry.bundle_dir,
          filesByPath,
          rawIndex.report.file,
        ),
      ]);
      return {
        entry,
        manifest,
        scoresItems: scoresDoc.items,
        reportDoc,
      };
    }),
  );

  const walkthroughBundle: VerifiedWalkthroughBundleInput = {
    entry: bundlesIndex.walkthrough,
    manifest: walkthroughLoaded.manifest,
    tracesItems: wtTracesDoc.items,
    scoresItems: wtScoresDoc.items,
  };

  return assembleViewerDataset({
    bundlesIndex,
    comparison,
    datasetManifest,
    policyDoc,
    methodSpec,
    heldOutTickets: ticketsDoc.items,
    heldOutLabels: labelsDoc.items,
    subjectBundles,
    walkthroughBundle,
    browserVerified: Boolean(subtle),
  });
}

let cachedPromise: Promise<ViewerDataset> | null = null;

export function loadViewerDataset(): Promise<ViewerDataset> {
  if (!cachedPromise) {
    cachedPromise = fetchAndVerifyViewerDataset();
  }
  return cachedPromise;
}
