import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import {
  extractExpectedDigest,
  formatMoney,
  formatPercent,
  outcomeCellClass,
  sha256Hex,
  shortDigest,
} from '../src/format.ts';

const rootDir = fileURLToPath(new URL('../..', import.meta.url));

describe('viewer formatters, SHA-256 helpers, and @field-kit/design pin', () => {
  it('formats cents into exact USD strings', () => {
    expect(formatMoney(0)).toBe('$0.00');
    expect(formatMoney(49999)).toBe('$499.99');
    expect(formatMoney(50000)).toBe('$500.00');
    expect(formatMoney(50001)).toBe('$500.01');
    expect(formatMoney(125000)).toBe('$1,250.00');
  });

  it('extracts expected SHA-256 stems from content-addressed paths', () => {
    const sha =
      '6ec621cd235b4a43adf7531314d2231c3b3480c989090ae6ea1e1c321a109918';
    expect(extractExpectedDigest(`bodies/${sha}.json`)).toBe(sha);
    expect(extractExpectedDigest(`bodies/${sha}.sse`)).toBe(sha);
    expect(shortDigest(sha)).toBe('6ec621cd235b…1a109918');
  });

  it('computes WebCrypto SHA-256 matching known test vector', async () => {
    const bytes = new TextEncoder().encode('abc');
    const hex = await sha256Hex(bytes);
    expect(hex).toBe(
      'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
    );
  });

  it('maps ticket score outcomes to wall cell classes', () => {
    expect(outcomeCellClass(undefined)).toBe('cell');
    expect(
      outcomeCellClass({
        outcome: 'resolved_correctly',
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
    expect(formatPercent(0.5)).toBe('50.0%');
  });

  it('matches frozen dataset manifest counts and digest', () => {
    const manifest = JSON.parse(
      readFileSync(resolve(rootDir, 'data/tickets/manifest.json'), 'utf8'),
    );
    expect(manifest.counts.held_out).toBe(300);
    expect(manifest.counts.development).toBe(100);
    expect(manifest.counts.total).toBe(400);
    expect(manifest.files['held_out.jsonl'].sha256).toMatch(/^[0-9a-f]{64}$/);
  });

  it('pins @field-kit/design to field-kit main 4c93048830f0 and verifies every file digest', () => {
    const vendored = JSON.parse(
      readFileSync(
        resolve(rootDir, 'web/vendor/field-kit-design/VENDORED.json'),
        'utf8',
      ),
    );
    expect(vendored.package).toBe('@field-kit/design');
    expect(vendored.commit).toBe('4c93048830f04846f525746f1b6e765e60431bca');
    const entries = vendored.entries as Array<{ path: string; sha256: string }>;
    expect(entries.length).toBeGreaterThan(20);
    for (const { path: relPath, sha256: expectedSha } of entries) {
      const actualSha = createHash('sha256')
        .update(readFileSync(resolve(rootDir, relPath)))
        .digest('hex');
      expect(actualSha).toBe(expectedSha);
    }
  });
});
