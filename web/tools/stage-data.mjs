import { createHash } from 'node:crypto';
import {
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fieldFaviconSVG } from '@field-kit/design';

const rootDir = fileURLToPath(new URL('../..', import.meta.url));
const publicDir = resolve(rootDir, 'web/public');

function sha256Bytes(buf) {
  return createHash('sha256').update(buf).digest('hex');
}

function verifyBundleOnDisk(entry) {
  const manifestAbs = resolve(rootDir, entry.manifest_path);
  const releaseAbs = resolve(rootDir, entry.release_path);
  if (!existsSync(manifestAbs) || !existsSync(releaseAbs)) {
    throw new Error(`Missing manifest or release file for ${entry.bundle_dir}`);
  }
  const manifestBytes = readFileSync(manifestAbs);
  const manifestSha = sha256Bytes(manifestBytes);
  if (manifestSha !== entry.manifest_sha256) {
    throw new Error(
      `Bundle manifest SHA-256 mismatch at ${entry.manifest_path}: expected ${entry.manifest_sha256}, got ${manifestSha}`,
    );
  }
  const releaseDoc = JSON.parse(readFileSync(releaseAbs, 'utf8'));
  if (
    releaseDoc.manifest?.sha256 !== manifestSha ||
    releaseDoc.manifest?.bytes !== manifestBytes.byteLength
  ) {
    throw new Error(`Release manifest binding mismatch at ${entry.release_path}`);
  }

  const manifest = JSON.parse(manifestBytes.toString('utf8'));
  for (const fileEntry of manifest.files ?? []) {
    const fileAbs = resolve(rootDir, entry.bundle_dir, fileEntry.path);
    if (!existsSync(fileAbs)) {
      throw new Error(
        `Missing manifest-listed file ${fileEntry.path} in ${entry.bundle_dir}`,
      );
    }
    const raw = readFileSync(fileAbs);
    if (raw.byteLength !== fileEntry.bytes) {
      throw new Error(
        `Byte-length mismatch for ${entry.bundle_dir}/${fileEntry.path}`,
      );
    }
    const computed = sha256Bytes(raw);
    if (computed !== fileEntry.sha256) {
      throw new Error(
        `SHA-256 mismatch for ${entry.bundle_dir}/${fileEntry.path}`,
      );
    }
  }
  return manifest;
}

function stage() {
  const indexBytes = readFileSync(resolve(rootDir, 'bundles/latest.json'));
  const bundlesIndex = JSON.parse(indexBytes.toString('utf8'));
  if (bundlesIndex.schema !== 'support.bundles-index.v1') {
    throw new Error('Invalid bundles/latest.json schema');
  }

  const compRel = bundlesIndex.comparison?.path;
  if (typeof compRel !== 'string') {
    throw new Error('bundles/latest.json missing comparison.path');
  }
  const compBytes = readFileSync(resolve(rootDir, compRel));
  if (sha256Bytes(compBytes) !== bundlesIndex.comparison.sha256) {
    throw new Error('comparisons/latest.json SHA-256 disagrees with bundles/latest.json');
  }

  const allEntries = [
    ...(bundlesIndex.subject_models ?? []),
    bundlesIndex.walkthrough,
  ];
  const wtManifest = verifyBundleOnDisk(bundlesIndex.walkthrough);
  for (const subjEntry of bundlesIndex.subject_models ?? []) {
    verifyBundleOnDisk(subjEntry);
  }
  if (allEntries.length !== 4) {
    throw new Error(`Expected 4 bundles in latest.json, found ${allEntries.length}`);
  }

  const wtRawIndex = JSON.parse(
    readFileSync(
      resolve(
        rootDir,
        bundlesIndex.walkthrough.bundle_dir,
        wtManifest.evaluation.raw.file,
      ),
      'utf8',
    ),
  );
  const specRef = wtRawIndex.method_spec ?? wtRawIndex.commitments;
  const methodSpec = JSON.parse(
    readFileSync(
      resolve(rootDir, bundlesIndex.walkthrough.bundle_dir, specRef.file),
      'utf8',
    ),
  );

  const ticketsManifestBytes = readFileSync(
    resolve(rootDir, 'data/tickets/manifest.json'),
  );
  if (sha256Bytes(ticketsManifestBytes) !== methodSpec.dataset?.manifest_sha256) {
    throw new Error(
      'data/tickets/manifest.json SHA-256 disagrees with verified bundle method_spec',
    );
  }

  rmSync(publicDir, { recursive: true, force: true });
  mkdirSync(resolve(publicDir, 'data'), { recursive: true });
  writeFileSync(
    resolve(publicDir, 'favicon.svg'),
    `${fieldFaviconSVG()}\n`,
    'utf8',
  );

  for (const dirName of ['bundles', 'comparisons', 'commitments']) {
    const src = resolve(rootDir, dirName);
    if (existsSync(src)) {
      cpSync(src, resolve(publicDir, dirName), { recursive: true });
    }
  }
  writeFileSync(
    resolve(publicDir, 'data/tickets-manifest.json'),
    ticketsManifestBytes,
  );
}

stage();
