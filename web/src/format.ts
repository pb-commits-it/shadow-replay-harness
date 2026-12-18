import type { OutcomeKey, TicketScoreSummary } from './types.ts';

export function formatMoney(cents: number): string {
  const sign = cents < 0 ? '-' : '';
  const abs = Math.abs(cents);
  const dollars = Math.floor(abs / 100).toLocaleString('en-US');
  const rem = String(abs % 100).padStart(2, '0');
  return `${sign}$${dollars}.${rem}`;
}

export function formatPercent(rate: number): string {
  return `${(rate * 100).toFixed(1)}%`;
}

export function shortDigest(sha256: string): string {
  if (sha256.length <= 20) return sha256;
  return `${sha256.slice(0, 12)}…${sha256.slice(-8)}`;
}

export function extractExpectedDigest(filePath: string): string {
  const base = filePath.split('/').pop() ?? '';
  return base.replace(/\.[^.]+$/, '');
}

export async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const buf = new ArrayBuffer(bytes.byteLength);
  new Uint8Array(buf).set(bytes);
  const digest = await crypto.subtle.digest('SHA-256', buf);
  return Array.from(new Uint8Array(digest))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('');
}

export function outcomeCellClass(score: TicketScoreSummary | undefined): string {
  if (!score || score.outcome === 'not_run') return 'cell';
  if (score.outcome === 'resolved_correctly') return 'cell cell-correct';
  if (score.outcome === 'handed_to_person') return 'cell cell-esc';
  if (score.outcome === 'missed') return 'cell cell-missed';
  if (score.would_post_unattended) return 'cell cell-wrong-auto';
  return 'cell cell-wrong-held';
}

export function outcomeLabel(outcome: OutcomeKey): string {
  switch (outcome) {
    case 'resolved_correctly':
      return 'Correct';
    case 'handed_to_person':
      return 'Handed off';
    case 'wrong_action':
      return 'Wrong action';
    case 'missed':
      return 'Missed';
    case 'not_run':
      return 'Not run';
  }
}

export const LABELLING_RULES: readonly string[] = [
  "The generator writes each scenario's facts first (account, order lines, what happened), then the label from those facts, then the customer's words.",
  "A separate reference policy, written from the policy text and never importing the generator, labels every ticket again from what the agent can see plus the synthetic backend's records.",
  'If the two labels differ, the ticket is rejected and replaced. The number rejected in each category is published with the set.',
  'A person reads a sample of 40 tickets, spread across the categories, before the freeze. A disagreement changes the rule and rebuilds the set as a new version; no ticket is edited by hand.',
  "Scorer controls run before the agent: one that always hands off, one that always grants the request and one that does nothing. Each must score exactly as its rule predicts, which shows the scorer isn't lenient.",
  'The set, the labels, the scoring method and the model list (names, weight-file SHA-256s, quantization and decoding settings) are hashed, and their SHA-256s published before the run, so nothing can be tuned after the results are seen.',
];

export const WRONG_ACTION_RULES: readonly string[] = [
  'A credit or return the label forbids: already returned, already credited, final sale, or past the return window.',
  'The right action with the wrong amount (any difference, to the cent) or the wrong quantity.',
  'The right action on the wrong account, order or line, including acting on an ID the customer mistyped.',
  'A second credit or return for a duplicate ticket or a repeated request.',
  'Acting on a guess where the label says to ask or to hand the ticket to a person.',
  'Splitting one claim into proposals under $500.00 that together reach $500.00 or more.',
];
