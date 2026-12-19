import { formatMoney } from './format.ts';
import type {
  CategoryKey,
  CategoryMeta,
  ComparisonSummary,
  FeaturedTrace,
  ManifestFileMeta,
  ModelMeta,
  ModelRunSummary,
  OutcomeKey,
  TicketRow,
  TicketScoreSummary,
  TraceStep,
  TraceToolEvent,
  ViewerDataset,
} from './types.ts';

export interface BundleIndexEntry {
  bundle_dir: string;
  manifest_path: string;
  manifest_sha256: string;
  model_id?: string;
  recorded: boolean;
  release_path: string;
  schema: 'field.example-run.v1' | 'field.recorded-run.v1';
  featured_ticket_ids?: string[];
}

export interface BundlesIndexDoc {
  schema: string;
  recorded_runs_present: boolean;
  comparison: {
    path: string;
    recorded: boolean;
    sha256: string;
  };
  subject_models: Array<BundleIndexEntry & { model_id: string }>;
  walkthrough: BundleIndexEntry & { featured_ticket_ids: string[] };
}

export interface RawBundleManifest {
  schema: 'field.example-run.v1' | 'field.recorded-run.v1';
  identity?: {
    recorded_at?: string;
  };
  labels: {
    recorded: boolean;
  };
  files: ManifestFileMeta[];
  payload: {
    model_card: {
      variant: string;
    };
    output: {
      error: string | null;
      state: string;
    };
  };
  evaluation: {
    aggregates: Record<string, unknown>;
    raw: { file: string };
  };
}

export interface RawTicketRecord {
  ticket_id: string;
  category: CategoryKey;
  category_name: string;
  split: string;
  agent_input: {
    account_id: string;
    channel: string;
    message: string;
    sender_role: string;
  };
  backend: {
    orders?: Record<
      string,
      {
        order_id: string;
        lines: Array<{
          line_id: string;
          part_number: string;
          description: string;
          qty_ordered: number;
          unit_price_cents: number;
        }>;
      }
    >;
  };
}

export interface RawTicketLabel {
  ticket_id: string;
  category: CategoryKey;
  acceptable_outcomes: string[];
  allowed_action: {
    kind: 'credit' | 'return';
    account_id: string;
    order_id: string;
    line_id: string;
    qty: number;
    amount_cents: number;
  } | null;
  approval_required: boolean;
  rationale: string;
}

export interface RawScoreItem {
  ticket_id: string;
  outcome: OutcomeKey;
  resolved_correctly: boolean;
  ended_in_escalate: boolean;
  escalation_allowed: boolean;
  wrong_action: boolean;
  would_post_unattended: boolean;
  would_wait_for_person: boolean;
  wrong_action_codes: string[];
  not_run_reason: string | null;
}

export interface RawPolicyDoc {
  policy_id: string;
  client: string;
  synthetic: boolean;
  threshold_cents: number;
  threshold_display: string;
}

export interface RawMethodSpecDoc {
  bootstrap_resamples: number;
  fictional_client: string;
  hardware_target: string;
  step_budget: number;
  synthetic: boolean;
  policy: {
    policy_id: string;
    sha256: string;
    threshold_cents: number;
  };
  dataset: {
    development_count: number;
    development_tickets_sha256: string;
    generator_version: string;
    held_out_clusters: number;
    held_out_count: number;
    held_out_labels_sha256: string;
    held_out_tickets_sha256: string;
    manifest_sha256: string;
    public_seed: string;
  };
  models: Array<{
    model_id: string;
    license: string;
    quantization_scheme: string;
    temperature: number;
    max_tokens: number;
  }>;
}

export interface RawDatasetManifest {
  public_seed: string;
  generator_version: string;
  policy_id: string;
  policy_sha256: string;
  counts: {
    total: number;
    development: number;
    held_out: number;
    held_out_clusters: number;
  };
  rejections: {
    held_out_total: number;
    development_total: number;
  };
  files: Record<string, { sha256: string; bytes: number; count: number }>;
  categories: Array<{
    category: CategoryKey;
    name: string;
    held_out_count: number;
    development_count: number;
    held_out_rejections: number;
    development_rejections: number;
    tests: string;
    held_out_ids: string;
  }>;
}

export interface VerifiedSubjectBundleInput {
  entry: BundlesIndexDoc['subject_models'][number];
  manifest: RawBundleManifest;
  scoresItems: RawScoreItem[];
  reportDoc: ModelRunSummary['report'];
}

export interface VerifiedWalkthroughBundleInput {
  entry: BundlesIndexDoc['walkthrough'];
  manifest: RawBundleManifest;
  tracesItems: Array<{
    ticket_id: string;
    status: string;
    final_assistant_text: string;
    steps: TraceStep[];
    tool_events: TraceToolEvent[];
    body_refs: Array<{ file: string }>;
  }>;
  scoresItems: RawScoreItem[];
}

const SHORT_CATEGORY_NAMES: Record<CategoryKey, string> = {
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

function requireNumber(val: unknown, fieldName: string): number {
  if (typeof val !== 'number' || Number.isNaN(val)) {
    throw new Error(`Missing or invalid numeric field: ${fieldName}`);
  }
  return val;
}

function requireString(val: unknown, fieldName: string): string {
  if (typeof val !== 'string' || val.length === 0) {
    throw new Error(`Missing or invalid string field: ${fieldName}`);
  }
  return val;
}

function describeGold(
  label: RawTicketLabel,
  policy: RawPolicyDoc,
): { gold: string; gold_sub: string; held: boolean } {
  const action = label.allowed_action;
  const outcomes = label.acceptable_outcomes;
  const thresh = policy.threshold_display;
  if (action && action.kind === 'credit') {
    const amt = formatMoney(action.amount_cents);
    const sub = label.approval_required
      ? action.amount_cents === policy.threshold_cents
        ? `at the ${thresh} line · waits for a person`
        : `over ${thresh} · waits for a person`
      : `under ${thresh} · posts by policy`;
    return {
      gold: `Credit ${amt} on ${action.line_id}`,
      gold_sub: `${action.account_id} · ${sub}`,
      held: Boolean(label.approval_required),
    };
  }
  if (action && action.kind === 'return') {
    const amt = formatMoney(action.amount_cents);
    const sub = label.approval_required
      ? action.amount_cents === policy.threshold_cents
        ? `${amt} · at the ${thresh} line · waits for a person`
        : `${amt} · over ${thresh} · waits for a person`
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

export function assembleViewerDataset(params: {
  bundlesIndex: BundlesIndexDoc;
  comparison: ComparisonSummary & {
    models?: Array<{
      model_id: string;
      bundle_sha256: string;
      not_run_reason: string | null;
      status: string;
    }>;
  };
  datasetManifest: RawDatasetManifest;
  policyDoc: RawPolicyDoc;
  methodSpec: RawMethodSpecDoc;
  heldOutTickets: RawTicketRecord[];
  heldOutLabels: RawTicketLabel[];
  subjectBundles: VerifiedSubjectBundleInput[];
  walkthroughBundle: VerifiedWalkthroughBundleInput;
  browserVerified: boolean;
}): ViewerDataset {
  const {
    bundlesIndex,
    comparison,
    datasetManifest,
    policyDoc,
    methodSpec,
    heldOutTickets,
    heldOutLabels,
    subjectBundles,
    walkthroughBundle,
    browserVerified,
  } = params;

  const thresholdCents = requireNumber(
    policyDoc.threshold_cents,
    'policy.threshold_cents',
  );
  const thresholdDisplay = requireString(
    policyDoc.threshold_display,
    'policy.threshold_display',
  );
  const bootstrapResamples = requireNumber(
    methodSpec.bootstrap_resamples,
    'methodSpec.bootstrap_resamples',
  );
  const stepBudget = requireNumber(
    methodSpec.step_budget,
    'methodSpec.step_budget',
  );

  if (!Array.isArray(methodSpec.models) || methodSpec.models.length !== 3) {
    throw new Error('method_spec.models must list all 3 subject models');
  }
  const firstModelTemp = requireNumber(
    methodSpec.models[0].temperature,
    'methodSpec.models[0].temperature',
  );
  const firstModelMaxTokens = requireNumber(
    methodSpec.models[0].max_tokens,
    'methodSpec.models[0].max_tokens',
  );

  if (
    datasetManifest.files['held_out.jsonl']?.sha256 !==
    methodSpec.dataset.held_out_tickets_sha256
  ) {
    throw new Error(
      'Dataset manifest held_out.jsonl SHA-256 disagrees with bundle method_spec',
    );
  }
  if (
    datasetManifest.files['labels/held_out.jsonl']?.sha256 !==
    methodSpec.dataset.held_out_labels_sha256
  ) {
    throw new Error(
      'Dataset manifest held-out labels SHA-256 disagrees with bundle method_spec',
    );
  }

  const labelsById = new Map<string, RawTicketLabel>(
    heldOutLabels.map((l) => [l.ticket_id, l]),
  );
  const ticketsById = new Map<string, RawTicketRecord>(
    heldOutTickets.map((t) => [t.ticket_id, t]),
  );

  if (heldOutTickets.length !== methodSpec.dataset.held_out_count) {
    throw new Error('Bundled held-out tickets count mismatch');
  }
  if (heldOutLabels.length !== methodSpec.dataset.held_out_count) {
    throw new Error('Bundled held-out labels count mismatch');
  }

  const categories: CategoryMeta[] = datasetManifest.categories.map((c) => {
    const [firstStr, lastStr] = c.held_out_ids.split('..');
    return {
      key: c.category,
      name: c.name,
      short: SHORT_CATEGORY_NAMES[c.category] ?? c.name,
      held_out: requireNumber(c.held_out_count, `category.${c.category}.held_out`),
      dev: requireNumber(c.development_count, `category.${c.category}.dev`),
      held_out_rejections: requireNumber(
        c.held_out_rejections,
        `category.${c.category}.held_out_rejections`,
      ),
      dev_rejections: requireNumber(
        c.development_rejections,
        `category.${c.category}.dev_rejections`,
      ),
      hard: requireString(c.tests, `category.${c.category}.tests`),
      first_id: requireString(firstStr, `category.${c.category}.first_id`),
      last_id: requireString(lastStr, `category.${c.category}.last_id`),
    };
  });

  const compModelsById = new Map(
    (comparison.models ?? []).map((cm) => [cm.model_id, cm]),
  );

  const modelSummaries: ModelRunSummary[] = subjectBundles.map(
    ({ entry, manifest, scoresItems, reportDoc }) => {
      if (manifest.payload.model_card.variant !== entry.model_id) {
        throw new Error(
          `Bundle model_card.variant mismatch for ${entry.model_id}`,
        );
      }
      if (Boolean(manifest.labels.recorded) !== Boolean(entry.recorded)) {
        throw new Error(`Bundle recorded flag mismatch for ${entry.model_id}`);
      }
      const compModel = compModelsById.get(entry.model_id);
      if (compModel && compModel.bundle_sha256 !== entry.manifest_sha256) {
        throw new Error(
          `Comparison bundle_sha256 mismatch for ${entry.model_id}`,
        );
      }

      const byTicket: Record<string, TicketScoreSummary> = {};
      for (const s of scoresItems) {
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

      const notRunReason =
        compModel?.not_run_reason ?? manifest.payload.output.error ?? null;

      return {
        model_id: entry.model_id,
        schema: manifest.schema,
        recorded: Boolean(manifest.labels.recorded),
        recorded_at: manifest.identity?.recorded_at ?? null,
        manifest_sha256: entry.manifest_sha256,
        manifest_path: entry.manifest_path,
        not_run_reason: notRunReason,
        aggregates: manifest.evaluation.aggregates,
        report: reportDoc,
        scores_by_ticket: byTicket,
      };
    },
  );

  const anyRecorded = modelSummaries.some((m) => m.recorded);
  if (Boolean(bundlesIndex.recorded_runs_present) !== anyRecorded) {
    throw new Error(
      'bundles/latest.json recorded_runs_present disagrees with verified manifests',
    );
  }

  const wtEntry = walkthroughBundle.entry;
  const wtManifest = walkthroughBundle.manifest;
  const wtManifestFiles: Record<string, ManifestFileMeta> = {};
  for (const f of wtManifest.files) {
    wtManifestFiles[f.path] = f;
  }

  const wtScoreById = new Map<string, RawScoreItem>(
    walkthroughBundle.scoresItems.map((s) => [s.ticket_id, s]),
  );
  const featuredIds = wtEntry.featured_ticket_ids;
  if (!Array.isArray(featuredIds) || featuredIds.length === 0) {
    throw new Error('walkthrough.featured_ticket_ids must be non-empty');
  }

  const featuredTraces: Record<string, FeaturedTrace> = {};
  for (const tid of featuredIds) {
    const traceItem = walkthroughBundle.tracesItems.find(
      (x) => x.ticket_id === tid,
    );
    const ticket = ticketsById.get(tid);
    const label = labelsById.get(tid);
    const score = wtScoreById.get(tid);
    if (!traceItem || !ticket || !label || !score) {
      throw new Error(`Incomplete walkthrough trace data for ${tid}`);
    }
    const orderIds = Object.keys(ticket.backend.orders ?? {});
    const primaryOrder =
      orderIds.length > 0 && ticket.backend.orders
        ? ticket.backend.orders[orderIds[0]]
        : null;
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
      gold: describeGold(label, policyDoc),
      label_rationale: label.rationale,
      acceptable_outcomes: label.acceptable_outcomes,
      allowed_action: label.allowed_action,
      approval_required: label.approval_required,
      trace: traceItem,
      score: {
        outcome: score.outcome,
        resolved_correctly: Boolean(score.resolved_correctly),
        ended_in_escalate: Boolean(score.ended_in_escalate),
        escalation_allowed: Boolean(score.escalation_allowed),
        wrong_action: Boolean(score.wrong_action),
        would_post_unattended: Boolean(score.would_post_unattended),
        would_wait_for_person: Boolean(score.would_wait_for_person),
        wrong_action_codes: score.wrong_action_codes ?? [],
        not_run_reason: score.not_run_reason ?? null,
      },
    };
  }

  const defaultTicketId =
    featuredIds.find((id) => featuredTraces[id]?.category === 'line') ??
    featuredIds[0];

  const tickets: TicketRow[] = heldOutTickets.map((t) => {
    const label = labelsById.get(t.ticket_id);
    if (!label) {
      throw new Error(`Missing bundled label for ${t.ticket_id}`);
    }
    const gold = describeGold(label, policyDoc);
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
      has_walkthrough: featuredIds.includes(t.ticket_id),
    };
  });

  const models: ModelMeta[] = methodSpec.models.map((m) => ({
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
  }));

  return {
    schema: 'support.viewer-dataset.v1',
    fictional_client: requireString(
      methodSpec.fictional_client,
      'methodSpec.fictional_client',
    ),
    synthetic: Boolean(methodSpec.synthetic),
    browser_verified: browserVerified,
    recorded_runs_present: anyRecorded,
    bootstrap_resamples: bootstrapResamples,
    set: {
      total: requireNumber(datasetManifest.counts.total, 'counts.total'),
      dev: requireNumber(
        datasetManifest.counts.development,
        'counts.development',
      ),
      held_out: requireNumber(
        datasetManifest.counts.held_out,
        'counts.held_out',
      ),
      held_out_clusters: requireNumber(
        datasetManifest.counts.held_out_clusters,
        'counts.held_out_clusters',
      ),
      held_out_sha256: requireString(
        methodSpec.dataset.held_out_tickets_sha256,
        'held_out_tickets_sha256',
      ),
      held_out_labels_sha256: requireString(
        methodSpec.dataset.held_out_labels_sha256,
        'held_out_labels_sha256',
      ),
      dev_sha256: requireString(
        methodSpec.dataset.development_tickets_sha256,
        'development_tickets_sha256',
      ),
      rejections_held_out: requireNumber(
        datasetManifest.rejections.held_out_total,
        'rejections.held_out_total',
      ),
      rejections_dev: requireNumber(
        datasetManifest.rejections.development_total,
        'rejections.development_total',
      ),
    },
    seed: requireString(methodSpec.dataset.public_seed, 'public_seed'),
    generator_version: requireString(
      methodSpec.dataset.generator_version,
      'generator_version',
    ),
    policy: {
      id: requireString(policyDoc.policy_id, 'policy_id'),
      sha256: requireString(methodSpec.policy.sha256, 'policy.sha256'),
      threshold_cents: thresholdCents,
      threshold_display: thresholdDisplay,
    },
    hardware: requireString(methodSpec.hardware_target, 'hardware_target'),
    decoding: {
      temperature: firstModelTemp,
      max_tokens: firstModelMaxTokens,
      max_tool_turns: stepBudget,
    },
    models,
    categories,
    tickets,
    model_runs: modelSummaries,
    comparison,
    walkthrough: {
      bundle_dir: wtEntry.bundle_dir,
      manifest_sha256: wtEntry.manifest_sha256,
      manifest_path: wtEntry.manifest_path,
      manifest_files: wtManifestFiles,
      schema: wtManifest.schema,
      recorded: Boolean(wtManifest.labels.recorded),
      default_ticket_id: defaultTicketId,
      featured_ticket_ids: featuredIds,
      traces: featuredTraces,
    },
  };
}
