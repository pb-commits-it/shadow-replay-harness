import { sha256Hex } from './format.ts';
import type { ViewerDataset } from './types.ts';

interface DatasetDigestPin {
  file: string;
  sha256: string;
  bundles_index_sha256: string;
}

interface BundlesIndexDoc {
  subject_models: Array<{
    bundle_dir: string;
    manifest_path: string;
    manifest_sha256: string;
    release_path: string;
  }>;
  walkthrough: {
    bundle_dir: string;
    manifest_path: string;
    manifest_sha256: string;
    release_path: string;
  };
}

interface ReleaseDoc {
  manifest: {
    bytes: number;
    path: string;
    sha256: string;
  };
}

async function fetchBytes(url: string): Promise<Uint8Array> {
  const res = await fetch(url);
  if (!res.ok) {
    throw new Error(`Failed to fetch ${url}: HTTP ${res.status}`);
  }
  return new Uint8Array(await res.arrayBuffer());
}

async function fetchAndVerifyViewerDataset(): Promise<ViewerDataset> {
  const datasetBytes = await fetchBytes('data/viewer-dataset.json');
  const subtle = globalThis.crypto?.subtle;

  if (subtle) {
    const pinBytes = await fetchBytes('data/viewer-dataset.sha256.json');
    const pin = JSON.parse(new TextDecoder().decode(pinBytes)) as DatasetDigestPin;

    const computedDatasetSha = await sha256Hex(datasetBytes);
    if (computedDatasetSha !== pin.sha256) {
      throw new Error(
        `Viewer dataset SHA-256 mismatch: expected ${pin.sha256}, got ${computedDatasetSha}`,
      );
    }

    const indexBytes = await fetchBytes('bundles/latest.json');
    const computedIndexSha = await sha256Hex(indexBytes);
    if (computedIndexSha !== pin.bundles_index_sha256) {
      throw new Error(
        `bundles/latest.json SHA-256 mismatch: expected ${pin.bundles_index_sha256}, got ${computedIndexSha}`,
      );
    }

    const indexDoc = JSON.parse(
      new TextDecoder().decode(indexBytes),
    ) as BundlesIndexDoc;
    const bundleEntries = [...indexDoc.subject_models, indexDoc.walkthrough];
    await Promise.all(
      bundleEntries.map(async (entry) => {
        const [manifestBytes, releaseBytes] = await Promise.all([
          fetchBytes(entry.manifest_path),
          fetchBytes(entry.release_path),
        ]);
        const manifestSha = await sha256Hex(manifestBytes);
        if (manifestSha !== entry.manifest_sha256) {
          throw new Error(
            `Bundle manifest SHA-256 mismatch at ${entry.manifest_path}`,
          );
        }
        const releaseDoc = JSON.parse(
          new TextDecoder().decode(releaseBytes),
        ) as ReleaseDoc;
        if (
          releaseDoc.manifest.sha256 !== manifestSha ||
          releaseDoc.manifest.bytes !== manifestBytes.byteLength
        ) {
          throw new Error(
            `Bundle release.json manifest binding mismatch at ${entry.release_path}`,
          );
        }
      }),
    );
  }

  return JSON.parse(new TextDecoder().decode(datasetBytes)) as ViewerDataset;
}

let cachedPromise: Promise<ViewerDataset> | null = null;

export function loadViewerDataset(): Promise<ViewerDataset> {
  if (!cachedPromise) {
    cachedPromise = fetchAndVerifyViewerDataset();
  }
  return cachedPromise;
}
