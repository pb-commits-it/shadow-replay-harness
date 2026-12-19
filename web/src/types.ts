export type CategoryKey =
  | 'status'
  | 'returns'
  | 'credits'
  | 'line'
  | 'inelig'
  | 'ids'
  | 'dupes'
  | 'ambig'
  | 'person';

export type OutcomeKey =
  | 'correct'
  | 'resolved_correctly'
  | 'handed_to_person'
  | 'wrong_action'
  | 'missed'
  | 'not_run';

export interface ManifestFileMeta {
  bytes: number;
  mime: string;
  path: string;
  role: string;
  sha256: string;
}

export interface CheckedBody {
  file: string;
  expectedSha256: string;
  computedSha256: string | null;
  matches: boolean;
  verifiedBySubtle: boolean;
  bytes: number;
  preview: string | null;
}

export interface CategoryMeta {
  key: CategoryKey;
  name: string;
  short: string;
  held_out: number;
  dev: number;
  held_out_rejections: number;
  dev_rejections: number;
  hard: string;
  first_id: string;
  last_id: string;
}

export interface ModelMeta {
  id: string;
  key: 'q8' | 'nemo' | 'q14';
  name: string;
  licence: string;
  quantization: string;
}

export interface TicketRow {
  id: string;
  category: CategoryKey;
  category_name: string;
  account_id: string;
  channel: string;
  sender_role: string;
  ask: string;
  gold: string;
  gold_sub: string;
  held: boolean;
  has_walkthrough: boolean;
}

export interface TicketScoreSummary {
  outcome: OutcomeKey;
  resolved_correctly?: boolean;
  ended_in_escalate: boolean;
  escalation_allowed: boolean;
  wrong_action: boolean;
  would_post_unattended: boolean;
  would_wait_for_person: boolean;
  wrong_action_codes: string[];
  missed_reason?: string | null;
  not_run_reason: string | null;
}

export interface TicketScoreFull extends TicketScoreSummary {
  resolved_correctly: boolean;
  missed_reason: string | null;
}

export interface Interval95 {
  low: number;
  high: number;
  method?: string;
}

export interface RateSummary {
  numerator: number;
  denominator: number;
  rate: number;
  ci95: Interval95;
}

export interface PairedMetricDiff {
  ci95: { low: number; high: number };
  difference: number;
  excludes_zero: boolean;
  model_a_rate: number;
  model_b_rate: number;
  verdict: string;
}

export interface ComparisonPair {
  comparable: boolean;
  model_a: string;
  model_b: string;
  reason: string | null;
  metrics: Record<
    | 'resolved_correctly'
    | 'handed_to_person'
    | 'wrong_action'
    | 'would_post_unattended',
    PairedMetricDiff
  > | null;
}

export interface ComparisonSummary {
  schema: 'replay.comparison.v1';
  recorded: boolean;
  example: boolean;
  denominator: number;
  bootstrap_resamples: number;
  pairs: ComparisonPair[];
}

export interface TraceToolCall {
  id: string;
  name: string;
  arguments_raw: string;
}

export interface TraceStep {
  step_index: number;
  finish_reason: string | null;
  assistant_text: string;
  received_ns: string;
  first_chunk_ns: string | null;
  delivered_ns: string | null;
  error?: string | null;
  request_body: { file: string };
  response_body: { file: string } | null;
  tool_calls: TraceToolCall[];
}

export interface TraceToolEvent {
  step: number;
  tool: string;
  arguments: Record<string, unknown>;
  result: Record<string, unknown>;
}

export interface RawTraceItem {
  ticket_id: string;
  status: string;
  failure_reason?: string | null;
  final_assistant_text: string;
  steps: TraceStep[];
  tool_events: TraceToolEvent[];
  body_refs: Array<{ file: string }>;
}

export interface TicketDetailBase {
  ticket_id: string;
  category: CategoryKey;
  category_name: string;
  split: string;
  sender_role: string;
  channel: string;
  account_id: string;
  message: string;
  primary_order_id: string | null;
  order_lines: Array<{
    line_id: string;
    part_number: string;
    description: string;
    qty_ordered: number;
    unit_price_cents: number;
    line_total_cents: number;
    hit: boolean;
  }>;
  gold: {
    gold: string;
    gold_sub: string;
    held: boolean;
  };
  label_rationale: string;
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
}

export interface FeaturedTrace extends TicketDetailBase {
  trace: RawTraceItem;
  score: TicketScoreFull;
}

export interface ModelRunSummary {
  model_id: string;
  bundle_dir: string;
  schema: 'field.example-run.v1' | 'field.recorded-run.v1';
  recorded: boolean;
  recorded_at: string | null;
  manifest_sha256: string;
  manifest_path: string;
  manifest_files: Record<string, ManifestFileMeta>;
  not_run_reason: string | null;
  aggregates: Record<string, unknown>;
  report: {
    rates?: {
      resolved_correctly?: RateSummary;
      handed_to_person?: RateSummary & {
        splits?: {
          label_allowed: RateSummary;
          label_did_not_allow: RateSummary;
        };
      };
      wrong_action?: RateSummary & {
        by_code?: Record<string, number>;
        splits?: {
          rejected_by_backend: number;
          would_post_unattended: RateSummary;
          would_wait_for_person: RateSummary;
        };
      };
    };
  } | null;
  scores_by_ticket: Record<string, TicketScoreSummary>;
  scores_full_by_ticket: Record<string, TicketScoreFull>;
  traces_by_ticket: Record<string, RawTraceItem>;
}

export interface ResolvedTraceTarget {
  ticketId: string;
  sourceKey: string;
  isExample: boolean;
  bundleDir: string;
  manifestSha256: string;
  schema: 'field.example-run.v1' | 'field.recorded-run.v1';
  manifestFiles: Record<string, ManifestFileMeta>;
  detail: FeaturedTrace;
}

export interface ViewerDataset {
  schema: 'support.viewer-dataset.v1';
  fictional_client: string;
  synthetic: boolean;
  browser_verified: boolean;
  recorded_runs_present: boolean;
  bootstrap_resamples: number;
  set: {
    total: number;
    dev: number;
    held_out: number;
    held_out_clusters: number;
    held_out_sha256: string;
    held_out_labels_sha256: string;
    dev_sha256: string;
    rejections_held_out: number;
    rejections_dev: number;
  };
  seed: string;
  generator_version: string;
  policy: {
    id: string;
    sha256: string;
    threshold_cents: number;
    threshold_display: string;
  };
  hardware: string;
  decoding: {
    temperature: number;
    max_tokens: number;
    max_tool_turns: number;
  };
  models: ModelMeta[];
  categories: CategoryMeta[];
  tickets: TicketRow[];
  tickets_full_by_id: Record<string, TicketDetailBase>;
  model_runs: ModelRunSummary[];
  comparison: ComparisonSummary;
  walkthrough: {
    bundle_dir: string;
    manifest_sha256: string;
    manifest_path: string;
    manifest_files: Record<string, ManifestFileMeta>;
    schema: 'field.example-run.v1' | 'field.recorded-run.v1';
    recorded: boolean;
    default_ticket_id: string;
    featured_ticket_ids: string[];
    traces: Record<string, FeaturedTrace>;
  };
}
