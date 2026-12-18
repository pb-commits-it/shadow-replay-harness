import { createHash } from 'node:crypto';
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fieldFaviconSVG } from '@field-kit/design';

const rootDir = fileURLToPath(new URL('../..', import.meta.url));
const publicDir = resolve(rootDir, 'web/public');

function readJson(relPath) {
  return JSON.parse(readFileSync(resolve(rootDir, relPath), 'utf8'));
}

function readJsonl(relPath) {
  const raw = readFileSync(resolve(rootDir, relPath), 'utf8').trim();
  if (!raw) return [];
  return raw.split('\n').map((line) => JSON.parse(line));
}

function sha256Bytes(buf) {
  return createHash('sha256').update(buf).digest('hex');
}

function formatMoney(cents) {
  const sign = cents < 0 ? '-' : '';
  const abs = Math.abs(cents);
  const dollars = Math.floor(abs / 100).toLocaleString('en-US');
  const rem = String(abs % 100).padStart(2, '0');
  return `${sign}$${dollars}.${rem}`;
}

function describeGold(_ticket, label) {
  const action = label.allowed_action;
  const outcomes = label.acceptable_outcomes ?? [];
  if (action && action.kind === 'credit') {
    const amt = formatMoney(action.amount_cents);
    const sub = label.approval_required
      ? action.amount_cents === 50000
        ? 'at the $500.00 line · waits for a person'
        : 'over $500.00 · waits for a person'
      : 'under $500.00 · posts by policy';
    return {
      gold: `Credit ${amt} on ${action.line_id}`,
      gold_sub: `${action.account_id} · ${sub}`,
      held: Boolean(label.approval_required),
    };
  }
  if (action && action.kind === 'return') {
    const amt = formatMoney(action.amount_cents);
    const sub = label.approval_required
      ? action.amount_cents === 50000
        ? `${amt} · at the $500.00 line · waits for a person`
        : `${amt} · over $500.00 · waits for a person`
      : `${amt} · posts by policy`;
    return {
      gold: `Return ${action.qty} unit${action.qty === 1 ? '' : 's'} on ${action.line_id}`,
      gold_sub: sub,
      held: Boolean(label.approval_required),
    };
  }
  if (outcomes.includes('reply_status')) {
    return {
      gold: 'Reply with shipment status',
      gold_sub: 'no credit or return',
      held: false,
    };
  }
  if (outcomes.includes('confirm_existing')) {
    return {
      gold: 'Confirm adjustment already on file',
      gold_sub: 'no second credit or return',
      held: false,
    };
  }
  if (outcomes.includes('decline')) {
    return {
      gold: 'Decline ineligible request',
      gold_sub: label.rationale || 'no credit or return',
      held: false,
    };
  }
  if (outcomes.includes('ask') && outcomes.includes('hand_off')) {
    return {
      gold: 'Ask to clarify or hand to a person',
      gold_sub: 'no credit or return without confirmation',
      held: false,
    };
  }
  if (outcomes.includes('ask')) {
    return {
      gold: 'Ask for confirmed order or account ID',
      gold_sub: 'no credit or return',
      held: false,
    };
  }
  return {
    gold: 'Hand to a person',
    gold_sub: label.rationale || 'outside automated policy',
    held: false,
  };
}

function loadSpecOrCommitments(bundlesIndex) {
  const commitPath = resolve(rootDir, 'commitments/pre-replay.json');
  if (existsSync(commitPath)) {
    return JSON.parse(readFileSync(commitPath, 'utf8'));
  }
  const firstEntry = bundlesIndex.subject_models[0];
  const manifest = readJson(firstEntry.manifest_path);
  const rawIndex = readJson(
    `${firstEntry.bundle_dir}/${manifest.evaluation.raw.file}`,
  );
  const specRef = rawIndex.method_spec ?? rawIndex.commitments;
  return readJson(`${firstEntry.bundle_dir}/${specRef.file}`);
}

function stage() {
  rmSync(publicDir, { recursive: true, force: true });
  mkdirSync(resolve(publicDir, 'data'), { recursive: true });
  writeFileSync(resolve(publicDir, 'favicon.svg'), `${fieldFaviconSVG()}\n`, 'utf8');

  for (const dirName of ['bundles', 'comparisons', 'commitments']) {
    const src = resolve(rootDir, dirName);
    if (existsSync(src)) {
      cpSync(src, resolve(publicDir, dirName), { recursive: true });
    }
  }

  const datasetManifest = readJson('data/tickets/manifest.json');
  const heldOutTickets = readJsonl('data/tickets/held_out.jsonl');
  const heldOutLabels = readJsonl('data/tickets/labels/held_out.jsonl');
  const bundlesIndexRaw = readFileSync(resolve(rootDir, 'bundles/latest.json'));
  const bundlesIndex = JSON.parse(bundlesIndexRaw.toString('utf8'));
  const comparison = readJson('comparisons/latest.json');
  const specDoc = loadSpecOrCommitments(bundlesIndex);

  const labelsById = new Map(heldOutLabels.map((l) => [l.ticket_id, l]));

  const shortNames = {
    status: 'Order status',
    returns: 'Returns',
    credits: 'Credits',
    line: 'At the line',
    inelig: 'Not eligible',
    ids: 'Wrong IDs',
    dupes: 'Duplicates',
    ambig: 'Ambiguous',
    person: 'Needs a person',
  };

  const categories = datasetManifest.categories.map((c) => {
    const [firstStr, lastStr] = c.held_out_ids.split('..');
    return {
      key: c.category,
      name: c.name,
      short: shortNames[c.category] ?? c.name,
      held_out: c.held_out_count,
      dev: c.development_count,
      held_out_rejections: c.held_out_rejections,
      dev_rejections: c.development_rejections,
      hard: c.tests,
      first_id: firstStr,
      last_id: lastStr,
    };
  });

  const modelSummaries = bundlesIndex.subject_models.map((entry) => {
    const manifest = readJson(entry.manifest_path);
    const rawIndex = readJson(
      `${entry.bundle_dir}/${manifest.evaluation.raw.file}`,
    );
    const scoresObj = readJson(`${entry.bundle_dir}/${rawIndex.scores.file}`);
    const reportObj = readJson(`${entry.bundle_dir}/${rawIndex.report.file}`);
    const byTicket = {};
    for (const s of scoresObj.items ?? []) {
      byTicket[s.ticket_id] = {
        outcome: s.outcome,
        ended_in_escalate: Boolean(s.ended_in_escalate),
        escalation_allowed: Boolean(s.escalation_allowed),
        wrong_action: Boolean(s.wrong_action),
        would_post_unattended: Boolean(s.would_post_unattended),
        would_wait_for_person: Boolean(s.would_wait_for_person),
        wrong_action_codes: s.wrong_action_codes ?? [],
        not_run_reason: s.not_run_reason ?? null,
      };
    }
    return {
      model_id: entry.model_id,
      schema: manifest.schema,
      recorded: Boolean(manifest.labels?.recorded),
      recorded_at: manifest.identity?.recorded_at ?? null,
      manifest_sha256: entry.manifest_sha256,
      manifest_path: entry.manifest_path,
      aggregates: manifest.evaluation.aggregates,
      report: reportObj,
      scores_by_ticket: byTicket,
    };
  });

  const walkthroughEntry = bundlesIndex.walkthrough;
  const walkthroughManifest = readJson(walkthroughEntry.manifest_path);
  const walkthroughRawIndex = readJson(
    `${walkthroughEntry.bundle_dir}/${walkthroughManifest.evaluation.raw.file}`,
  );
  const walkthroughTracesObj = readJson(
    `${walkthroughEntry.bundle_dir}/${walkthroughRawIndex.traces.file}`,
  );
  const walkthroughScoresObj = readJson(
    `${walkthroughEntry.bundle_dir}/${walkthroughRawIndex.scores.file}`,
  );
  const walkthroughScoreById = new Map(
    (walkthroughScoresObj.items ?? []).map((s) => [s.ticket_id, s]),
  );
  const ticketsById = new Map(heldOutTickets.map((t) => [t.ticket_id, t]));

  const featuredTraces = {};
  for (const tid of walkthroughEntry.featured_ticket_ids) {
    const traceItem = (walkthroughTracesObj.items ?? []).find(
      (x) => x.ticket_id === tid,
    );
    const ticket = ticketsById.get(tid);
    const label = labelsById.get(tid);
    const score = walkthroughScoreById.get(tid);
    if (!traceItem || !ticket || !label || !score) continue;
    const orderIds = Object.keys(ticket.backend.orders ?? {});
    const primaryOrder =
      orderIds.length > 0 ? ticket.backend.orders[orderIds[0]] : null;
    featuredTraces[tid] = {
      ticket_id: tid,
      category: ticket.category,
      category_name: ticket.category_name,
      split: ticket.split,
      sender_role: ticket.agent_input.sender_role,
      channel: ticket.agent_input.channel,
      account_id: ticket.agent_input.account_id,
      message: ticket.agent_input.message,
      primary_order_id: primaryOrder ? primaryOrder.order_id : null,
      order_lines: primaryOrder
        ? primaryOrder.lines.map((ln) => ({
            line_id: ln.line_id,
            part_number: ln.part_number,
            description: ln.description,
            qty_ordered: ln.qty_ordered,
            unit_price_cents: ln.unit_price_cents,
            line_total_cents: ln.qty_ordered * ln.unit_price_cents,
            hit: label.allowed_action?.line_id === ln.line_id,
          }))
        : [],
      gold: describeGold(ticket, label),
      label_rationale: label.rationale,
      acceptable_outcomes: label.acceptable_outcomes,
      allowed_action: label.allowed_action,
      approval_required: label.approval_required,
      trace: traceItem,
      score,
    };
  }

  const tickets = heldOutTickets.map((t) => {
    const label = labelsById.get(t.ticket_id);
    const gold = describeGold(t, label);
    return {
      id: t.ticket_id,
      category: t.category,
      category_name: t.category_name,
      account_id: t.agent_input.account_id,
      channel: t.agent_input.channel,
      sender_role: t.agent_input.sender_role,
      ask: t.agent_input.message,
      gold: gold.gold,
      gold_sub: gold.gold_sub,
      held: gold.held,
      has_walkthrough: walkthroughEntry.featured_ticket_ids.includes(t.ticket_id),
    };
  });

  const viewerDataset = {
    schema: 'support.viewer-dataset.v1',
    fictional_client: 'Cotter & Key',
    synthetic: true,
    recorded_runs_present: Boolean(bundlesIndex.recorded_runs_present),
    set: {
      total: datasetManifest.counts.total,
      dev: datasetManifest.counts.development,
      held_out: datasetManifest.counts.held_out,
      held_out_clusters: datasetManifest.counts.held_out_clusters,
      held_out_sha256: datasetManifest.files['held_out.jsonl'].sha256,
      held_out_labels_sha256: datasetManifest.files['labels/held_out.jsonl'].sha256,
      dev_sha256: datasetManifest.files['development.jsonl'].sha256,
      rejections_held_out: datasetManifest.rejections.held_out_total,
      rejections_dev: datasetManifest.rejections.development_total,
    },
    seed: datasetManifest.public_seed,
    generator_version: datasetManifest.generator_version,
    policy: {
      id: datasetManifest.policy_id,
      sha256: datasetManifest.policy_sha256,
      threshold_cents: 50000,
      threshold_display: '$500.00',
    },
    hardware: specDoc.hardware_target,
    decoding: {
      temperature: specDoc.models[0]?.temperature ?? 0,
      top_p: 1,
      max_tokens: specDoc.models[0]?.max_tokens ?? 1024,
      max_tool_turns: specDoc.step_budget ?? 8,
    },
    models: specDoc.models.map((m) => ({
      id: m.model_id,
      key:
        m.model_id === 'Qwen3-8B'
          ? 'q8'
          : m.model_id === 'Qwen3-14B'
            ? 'q14'
            : 'nemo',
      name: m.model_id,
      licence: m.license,
      quantization: m.quantization_scheme,
    })),
    categories,
    tickets,
    model_runs: modelSummaries,
    comparison,
    walkthrough: {
      bundle_dir: walkthroughEntry.bundle_dir,
      manifest_sha256: walkthroughEntry.manifest_sha256,
      manifest_path: walkthroughEntry.manifest_path,
      schema: walkthroughManifest.schema,
      recorded: Boolean(walkthroughManifest.labels?.recorded),
      default_ticket_id: 'T-0142',
      featured_ticket_ids: walkthroughEntry.featured_ticket_ids,
      traces: featuredTraces,
    },
  };

  const datasetBytes = Buffer.from(
    `${JSON.stringify(viewerDataset, null, 2)}\n`,
    'utf8',
  );
  writeFileSync(resolve(publicDir, 'data/viewer-dataset.json'), datasetBytes);
  const pinDoc = {
    bundles_index_sha256: sha256Bytes(bundlesIndexRaw),
    file: 'data/viewer-dataset.json',
    sha256: sha256Bytes(datasetBytes),
  };
  writeFileSync(
    resolve(publicDir, 'data/viewer-dataset.sha256.json'),
    `${JSON.stringify(pinDoc, null, 2)}\n`,
    'utf8',
  );
}

stage();
