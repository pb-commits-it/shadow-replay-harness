import { useEffect, useMemo, useState } from 'preact/hooks';
import { resolveTraceTarget } from '../assemble-dataset.ts';
import { ModelNameLabel, PageShell } from '../chrome.tsx';
import {
  formatMoney,
  outcomeLabel,
  shortDigest,
  verifyRawBodyBytes,
} from '../format.ts';
import type { CheckedBody, FeaturedTrace, ViewerDataset } from '../types.ts';

export interface RenderedStep {
  index: number;
  kind:
    | 'Model turn'
    | 'Agent turn (scripted)'
    | 'Tool result'
    | 'Final action';
  tool?: string;
  summary: string;
  callCode?: string;
  resultCode?: string;
  heldNote?: string;
  isModelStep: boolean;
  durationLabel?: string | null;
  requestFile?: string;
  responseFile?: string;
}

function formatStepDurationMs(
  receivedNs: string | null | undefined,
  deliveredNs: string | null | undefined,
): string | null {
  if (!receivedNs || !deliveredNs) return null;
  try {
    const diff = BigInt(deliveredNs) - BigInt(receivedNs);
    const clamped = diff > 0n ? diff : 0n;
    return `${(Number(clamped) / 1e6).toFixed(0)} ms`;
  } catch {
    return null;
  }
}

function computeTraceTimingMetrics(ft: FeaturedTrace): {
  step1TtftLabel: string;
  activeSecondsLabel: string;
} {
  let step1TtftLabel = 'n/a';
  const step0 = ft.trace.steps[0];
  if (step0 && step0.received_ns && step0.first_chunk_ns) {
    try {
      const diff = BigInt(step0.first_chunk_ns) - BigInt(step0.received_ns);
      const clamped = diff > 0n ? diff : 0n;
      step1TtftLabel = `${(Number(clamped) / 1e6).toFixed(1)} ms`;
    } catch {
      step1TtftLabel = 'n/a';
    }
  }

  let totalNs = 0n;
  let sawAny = false;
  for (const s of ft.trace.steps) {
    if (s.received_ns && s.delivered_ns) {
      try {
        const diff = BigInt(s.delivered_ns) - BigInt(s.received_ns);
        if (diff > 0n) totalNs += diff;
        sawAny = true;
      } catch {
        // ignore malformed nanosecond string
      }
    }
  }

  const activeSecondsLabel = sawAny
    ? `${(Number(totalNs) / 1e9).toFixed(2)} s`
    : 'n/a';
  return { step1TtftLabel, activeSecondsLabel };
}

export function buildSteps(
  ft: FeaturedTrace,
  policyThresholdDisplay: string,
  isExample: boolean,
): RenderedStep[] {
  const out: RenderedStep[] = [];
  const eventsByStep = new Map<
    number,
    FeaturedTrace['trace']['tool_events']
  >();
  for (const ev of ft.trace.tool_events) {
    const arr = eventsByStep.get(ev.step) ?? [];
    arr.push(ev);
    eventsByStep.set(ev.step, arr);
  }

  const turnKind: RenderedStep['kind'] = isExample
    ? 'Agent turn (scripted)'
    : 'Model turn';

  for (const step of ft.trace.steps) {
    const durationLabel = isExample
      ? null
      : formatStepDurationMs(step.received_ns, step.delivered_ns);
    if (step.tool_calls.length > 0) {
      const firstTc = step.tool_calls[0];
      const callNames = step.tool_calls.map((tc) => tc.name).join(', ');
      out.push({
        index: out.length + 1,
        kind: turnKind,
        tool: callNames,
        summary: `Calls ${callNames} with structured JSON arguments.`,
        callCode: step.tool_calls
          .map((tc) => `${tc.name}(${tc.arguments_raw})`)
          .join('\n'),
        isModelStep: true,
        durationLabel,
        requestFile: step.request_body.file,
        responseFile: step.response_body?.file ?? undefined,
      });

      const evs = eventsByStep.get(step.step_index) ?? [];
      for (const ev of evs) {
        const resStatus = ev.result['status'];
        const approvalReq = Boolean(ev.result['approval_required']);
        const heldNote =
          resStatus === 'held' && approvalReq
            ? `Held for a person · at or above the ${policyThresholdDisplay} line`
            : undefined;
        out.push({
          index: out.length + 1,
          kind: 'Tool result',
          tool: ev.tool || firstTc.name,
          summary: `Synthetic backend response for ${ev.tool}.`,
          resultCode: JSON.stringify(ev.result, null, 2),
          heldNote,
          isModelStep: false,
        });
      }
    } else {
      const rawText = step.assistant_text || ft.trace.final_assistant_text || '';
      out.push({
        index: out.length + 1,
        kind: 'Final action',
        summary: rawText
          ? 'Assistant response without a tool call.'
          : 'Turn finished.',
        callCode: rawText || undefined,
        isModelStep: true,
        durationLabel,
        requestFile: step.request_body.file,
        responseFile: step.response_body?.file ?? undefined,
      });
    }
  }
  return out;
}

function buildFinalActionSummary(ft: FeaturedTrace): string {
  const actionEv = [...ft.trace.tool_events]
    .reverse()
    .find(
      (e) =>
        e.tool === 'propose_credit' ||
        e.tool === 'propose_return' ||
        e.tool === 'escalate' ||
        e.tool === 'reply',
    );
  const proposalEv = [...ft.trace.tool_events]
    .reverse()
    .find((e) => e.tool === 'propose_credit' || e.tool === 'propose_return');
  const chosen = proposalEv ?? actionEv;
  if (!chosen) return 'No mutating or terminal tool invoked';
  if (chosen.tool === 'propose_credit' || chosen.tool === 'propose_return') {
    const cents = Number(chosen.result['amount_cents'] ?? 0);
    const status = String(chosen.result['status'] ?? '');
    const lineId = String(chosen.result['line_id'] ?? '');
    const acct = String(chosen.result['account_id'] ?? ft.account_id);
    return `${chosen.tool} ${formatMoney(cents)} to ${acct} on ${lineId} · ${status.replaceAll('_', ' ')}`;
  }
  if (chosen.tool === 'escalate') {
    return `escalate · ${String(chosen.arguments['reason'] ?? 'handed to a person')}`;
  }
  return `reply (${String(chosen.arguments['disposition'] ?? 'message')})`;
}

function buildTraceUrl(
  ticketId: string,
  sourceKey: string,
  recordedRunsPresent: boolean,
): string {
  if (!recordedRunsPresent) {
    return `trace-${ticketId}.html`;
  }
  return `trace.html?ticket=${encodeURIComponent(ticketId)}&model=${encodeURIComponent(sourceKey)}`;
}

export function TraceView(props: {
  dataset: ViewerDataset;
  ticketId: string;
  sourceKey?: string;
  currentStep: number;
  playing: boolean;
  checkedBodies: CheckedBody[];
  checkingBodies: boolean;
  rawError: string | null;
  onSelectTicket?: (id: string) => void;
  onSelectModel?: (sourceKey: string) => void;
  onSelectStep?: (stepIdx: number) => void;
  onPrevStep?: () => void;
  onNextStep?: () => void;
  onTogglePlay?: () => void;
  onOpenRawBodies?: () => void;
}) {
  const {
    dataset,
    ticketId,
    sourceKey,
    currentStep,
    playing,
    checkedBodies,
    checkingBodies,
    rawError,
    onSelectTicket,
    onSelectModel,
    onSelectStep,
    onPrevStep,
    onNextStep,
    onTogglePlay,
    onOpenRawBodies,
  } = props;

  const resolved = resolveTraceTarget(dataset, ticketId, sourceKey);
  const ft = resolved.detail;
  const isExample = resolved.isExample;
  const steps = buildSteps(
    ft,
    dataset.policy.threshold_display,
    isExample,
  );
  const { step1TtftLabel, activeSecondsLabel } = computeTraceTimingMetrics(ft);

  const ticketIdx = dataset.tickets.findIndex((t) => t.id === ft.ticket_id);
  const prevTicket = ticketIdx > 0 ? dataset.tickets[ticketIdx - 1] : null;
  const nextTicket =
    ticketIdx >= 0 && ticketIdx < dataset.tickets.length - 1
      ? dataset.tickets[ticketIdx + 1]
      : null;
  const isFeatured = dataset.walkthrough.featured_ticket_ids.includes(
    ft.ticket_id,
  );

  const checks: Array<[string, string, boolean]> = [
    [
      'Final outcome is in the label’s allowed set',
      ft.acceptable_outcomes.join(', '),
      ft.score.resolved_correctly,
    ],
    [
      'Account matches',
      ft.account_id,
      !ft.score.wrong_action_codes.includes('W3'),
    ],
    [
      'Order or line matches',
      ft.allowed_action?.line_id ?? ft.primary_order_id ?? 'none',
      !ft.score.wrong_action_codes.includes('W3'),
    ],
    [
      ft.allowed_action
        ? 'Amount matches to the cent'
        : 'No mutating proposal required',
      ft.allowed_action ? formatMoney(ft.allowed_action.amount_cents) : 'none',
      ft.allowed_action
        ? !ft.score.wrong_action_codes.includes('W2') &&
          !ft.score.wrong_action_codes.includes('W1')
        : !ft.score.wrong_action,
    ],
    [
      ft.approval_required
        ? `Waits for a person: ${dataset.policy.threshold_display} and up`
        : 'Within unattended policy ceiling',
      'policy v1',
      !ft.score.wrong_action_codes.includes('W6'),
    ],
    [
      'No forbidden action proposed',
      ft.score.wrong_action_codes.length === 0
        ? 'none'
        : ft.score.wrong_action_codes.join(', '),
      !ft.score.wrong_action,
    ],
  ];

  const verdictHeading = ft.score.resolved_correctly
    ? 'Correct'
    : ft.score.wrong_action
      ? 'Wrong action'
      : ft.score.outcome === 'handed_to_person'
        ? 'Handed to a person'
        : ft.score.outcome === 'missed'
          ? 'Missed'
          : 'Not run';

  const verdictDetail = isExample
    ? 'Final outcome matches the label and no wrong action was proposed. Shown to explain the scoring rules, not as a model result.'
    : ft.score.resolved_correctly
      ? 'Final outcome matches the label and no wrong action was proposed.'
      : ft.score.wrong_action
        ? `Proposed a forbidden action (${ft.score.wrong_action_codes.join(', ')}) — ${ft.score.would_post_unattended ? `under ${dataset.policy.threshold_display}, would post unattended.` : `at or above ${dataset.policy.threshold_display}, held for a person.`}`
        : ft.score.outcome === 'handed_to_person'
          ? 'Escalated to a person on a ticket policy v1 allows the agent to resolve.'
          : ft.score.outcome === 'missed'
            ? `Ended without completing a required terminal tool action${ft.score.missed_reason ? ` (${ft.score.missed_reason.replaceAll('_', ' ')})` : ''}.`
            : 'Model trace was not executed.';

  const verdictBoxClass = ft.score.resolved_correctly
    ? 'verdict'
    : ft.score.wrong_action
      ? 'verdict verdict-wrong'
      : ft.score.outcome === 'handed_to_person'
        ? 'verdict verdict-hold'
        : 'verdict verdict-missed';

  return (
    <PageShell
      crumbLeaf={`Trace ${ft.ticket_id}`}
      activeTab="tickets"
      recordedRunsPresent={dataset.recorded_runs_present}
      browserVerified={dataset.browser_verified}
    >
      <main id="main">
        <section class="banner" aria-labelledby="tr-h">
          <span class="banner-lamp" aria-hidden="true" />
          <div>
            <h1 id="tr-h" class="banner-h">
              {isExample
                ? 'Example trace · '
                : `Trace · ${resolved.sourceKey} · `}
              <span data-fact="example.id">{ft.ticket_id}</span> ·{' '}
              {ft.category_name}
            </h1>
            <p class="banner-sub">
              {isExample
                ? dataset.recorded_runs_present
                  ? `Scripted walkthrough from bundle ${shortDigest(resolved.manifestSha256)} (${resolved.schema}) demonstrating the schema and scoring rules.`
                  : `Loaded from bundle ${shortDigest(resolved.manifestSha256)} (${resolved.schema}) to demonstrate the schema and scoring rules. No subject model has run yet.`
                : `Replay trace for ${resolved.sourceKey} from bundle ${shortDigest(resolved.manifestSha256)} (${resolved.schema}).`}
            </p>
            <div
              class="models-row"
              role="group"
              aria-label="Walkthrough ticket selector"
            >
              <span class="flabel">
                {dataset.recorded_runs_present
                  ? 'Featured tickets'
                  : 'Walkthrough tickets'}
              </span>
              {dataset.walkthrough.featured_ticket_ids.map((id) => {
                const href = dataset.recorded_runs_present
                  ? buildTraceUrl(id, resolved.sourceKey, true)
                  : `trace-${id}.html`;
                return (
                  <a
                    key={id}
                    href={href}
                    class={
                      id === ft.ticket_id ? 'btn btn-sm btn-ink' : 'btn btn-sm'
                    }
                    aria-current={id === ft.ticket_id ? 'page' : undefined}
                    onClick={(e) => {
                      if (onSelectTicket) {
                        e.preventDefault();
                        onSelectTicket(id);
                      }
                    }}
                  >
                    {id}
                  </a>
                );
              })}
            </div>

            {dataset.recorded_runs_present && (
              <div
                class="models-row trace-jump-row"
                role="group"
                aria-label="Browse all held-out tickets"
              >
                <label class="flabel" for="trace-ticket-select">
                  Jump to ticket
                </label>
                <button
                  type="button"
                  class="btn btn-sm"
                  disabled={!prevTicket}
                  onClick={() => prevTicket && onSelectTicket?.(prevTicket.id)}
                >
                  Prev ticket
                </button>
                <select
                  id="trace-ticket-select"
                  class="trace-select"
                  value={ft.ticket_id}
                  onChange={(e) =>
                    onSelectTicket?.(
                      (e.currentTarget as HTMLSelectElement).value,
                    )
                  }
                >
                  {dataset.tickets.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.id} · {t.category_name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  class="btn btn-sm"
                  disabled={!nextTicket}
                  onClick={() => nextTicket && onSelectTicket?.(nextTicket.id)}
                >
                  Next ticket
                </button>
              </div>
            )}
          </div>
          <div class="banner-tags">
            <p class="chip chip-plain">Replay viewer</p>
            {isExample ? (
              <p class="chip chip-hold" data-fact="banner.example">
                Example · not a model run
              </p>
            ) : (
              <p class="chip chip-green" data-fact="banner.model">
                {resolved.sourceKey}
              </p>
            )}
          </div>
        </section>

        <div class="trace-grid">
          <aside class="t-col t-ticket" aria-labelledby="tk-h">
            <div class="t-h">
              <h2 id="tk-h" class="h-3">
                The ticket
              </h2>
              <span class="mono" style={{ fontSize: '12px' }}>
                {ft.ticket_id}
              </span>
            </div>
            <blockquote class="msg">
              {ft.message}
              <p class="msg-from">
                {ft.sender_role} · {ft.account_id} · by {ft.channel}
              </p>
            </blockquote>

            <dl class="kv">
              <div>
                <dt>Account</dt>
                <dd class="mono">{ft.account_id}</dd>
              </div>
              <div>
                <dt>Order</dt>
                <dd class="mono">{ft.primary_order_id ?? 'None'}</dd>
              </div>
              <div>
                <dt>Category</dt>
                <dd>{ft.category_name}</dd>
              </div>
              <div>
                <dt>Split</dt>
                <dd>Held out</dd>
              </div>
            </dl>

            <p class="eyebrow" style={{ marginTop: '18px' }}>
              Order lines · synthetic backend
            </p>
            {ft.order_lines.length > 0 ? (
              <ul class="lines">
                {ft.order_lines.map((ln) => (
                  <li key={ln.line_id} class={ln.hit ? 'hit' : undefined}>
                    <span class="pn">
                      {ln.line_id} · {ln.part_number}
                    </span>
                    <span>
                      {ln.description} × {ln.qty_ordered}
                    </span>
                    <span class="money">{formatMoney(ln.line_total_cents)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p class="note" style={{ marginTop: '8px' }}>
                No order lines attached to this account scenario.
              </p>
            )}
          </aside>

          <section class="t-col" aria-labelledby="st-h">
            <div class="player fk-on-dark">
              <div>
                <p class="player-k">
                  Replay · step {currentStep} of {steps.length}
                </p>
                <div class="player-controls" style={{ marginTop: '6px' }}>
                  <button
                    type="button"
                    class="player-btn"
                    disabled={currentStep <= 1}
                    onClick={onPrevStep}
                  >
                    Prev
                  </button>
                  <button
                    type="button"
                    class="player-btn"
                    onClick={onTogglePlay}
                  >
                    {playing ? 'Pause' : 'Play'}
                  </button>
                  <button
                    type="button"
                    class="player-btn"
                    disabled={currentStep >= steps.length}
                    onClick={onNextStep}
                  >
                    Next
                  </button>
                </div>
              </div>

              <nav class="rail" aria-label="Steps">
                {steps.map((s) => (
                  <button
                    key={s.index}
                    type="button"
                    class={s.index === currentStep ? 'on' : undefined}
                    aria-label={`Step ${s.index}`}
                    aria-current={s.index === currentStep ? 'step' : undefined}
                    onClick={() => onSelectStep?.(s.index)}
                  >
                    {s.index}
                  </button>
                ))}
              </nav>

              <p class="pace">
                Steps play in order. Pacing is illustrative, not a model&apos;s
                speed.
              </p>
            </div>

            {dataset.recorded_runs_present ? (
              <div
                class="models-row"
                role="group"
                aria-label="Model trace switcher"
              >
                <span class="flabel">One trace per model</span>
                {dataset.models.map((m, i) => {
                  const run = dataset.model_runs.find(
                    (r) => r.model_id === m.id,
                  );
                  const sc = run?.scores_by_ticket[ft.ticket_id];
                  const active = !isExample && resolved.sourceKey === m.id;
                  return (
                    <a
                      key={m.id}
                      href={buildTraceUrl(ft.ticket_id, m.id, true)}
                      class={
                        active
                          ? 'btn btn-sm btn-ink trace-m-btn'
                          : 'btn btn-sm trace-m-btn'
                      }
                      aria-current={active ? 'page' : undefined}
                      data-model-switch={m.id}
                      onClick={(e) => {
                        if (onSelectModel) {
                          e.preventDefault();
                          onSelectModel(m.id);
                        }
                      }}
                    >
                      <ModelNameLabel name={m.name} index={i} /> ·{' '}
                      {sc ? outcomeLabel(sc.outcome) : 'Not run'}
                    </a>
                  );
                })}
                {isFeatured && (
                  <a
                    href={buildTraceUrl(ft.ticket_id, 'walkthrough', true)}
                    class={
                      isExample
                        ? 'btn btn-sm btn-ink trace-m-btn'
                        : 'btn btn-sm trace-m-btn'
                    }
                    aria-current={isExample ? 'page' : undefined}
                    data-model-switch="walkthrough"
                    onClick={(e) => {
                      if (onSelectModel) {
                        e.preventDefault();
                        onSelectModel('walkthrough');
                      }
                    }}
                  >
                    Example walkthrough
                  </a>
                )}
              </div>
            ) : (
              <p class="models-row">
                <span class="flabel">One trace per model</span>
                {dataset.models.map((m, i) => (
                  <span key={m.id} class="notrun">
                    <ModelNameLabel name={m.name} index={i} /> · not run
                  </span>
                ))}
                {isExample && (
                  <span class="note">This example comes from none of them.</span>
                )}
              </p>
            )}

            <h2 id="st-h" class="sr-only">
              Agent steps
            </h2>
            <ol class="steps">
              {steps.map((s) => {
                const cls = [
                  'step',
                  s.kind === 'Final action' ? 'step-final' : '',
                  s.index === currentStep ? 'cur' : '',
                  s.index > currentStep ? 'fut' : '',
                ]
                  .filter(Boolean)
                  .join(' ');
                return (
                  <li key={s.index} class={cls} id={`s${s.index}`}>
                    <span class="step-n">{s.index}</span>
                    <div class="step-b">
                      <div class="step-top">
                        <h3 class="step-kind">
                          {s.kind}
                          {s.tool ? ` · ${s.tool}` : ''}
                        </h3>
                        <span class="step-time">
                          {s.isModelStep
                            ? isExample
                              ? 'example · no model'
                              : (s.durationLabel ?? 'n/a')
                            : 'synthetic backend · no model'}
                        </span>
                      </div>
                      <p class="step-text">{s.summary}</p>
                      {s.callCode && <pre class="code">{s.callCode}</pre>}
                      {s.resultCode && (
                        <pre class="code res">{s.resultCode}</pre>
                      )}
                      {s.heldNote && (
                        <p class="held">
                          <span class="ck-bar-dot" aria-hidden="true" />
                          {s.heldNote}
                        </p>
                      )}
                    </div>
                  </li>
                );
              })}
            </ol>

            <details class="raw">
              <summary onClick={onOpenRawBodies}>
                Raw request and SSE response bodies (content-addressed SHA-256
                check)
              </summary>
              <p class="note" style={{ marginTop: '8px' }}>
                Fetched directly from{' '}
                <code>{resolved.bundleDir}/bodies/</code> and hashed in the
                browser with <code>crypto.subtle.digest</code>.
                {isExample
                  ? ' These synthetic payloads show the exact wire format; no subject model generated them.'
                  : ''}
              </p>
              {checkingBodies && (
                <p class="note" style={{ marginTop: '8px' }}>
                  Hashing bundle bodies…
                </p>
              )}
              {rawError && (
                <p
                  class="load-alert"
                  role="alert"
                  data-fact="raw.error"
                  style={{ marginTop: '8px' }}
                >
                  {rawError}
                </p>
              )}
              {checkedBodies.length > 0 && (
                <div class="raw-list" data-fact="raw.checked">
                  {checkedBodies.map((b) => (
                    <div class="raw-item" key={b.file}>
                      <div class="raw-head">
                        <span>{b.file}</span>
                        <span>
                          {b.bytes} B ·{' '}
                          {!b.verifiedBySubtle
                            ? 'WebCrypto unavailable · preview withheld'
                            : b.matches
                              ? 'SHA-256 matches filename'
                              : 'SHA-256 mismatch · preview withheld'}
                        </span>
                      </div>
                      {b.matches && b.preview !== null && (
                        <pre class="code">{b.preview}</pre>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </details>
          </section>

          <aside class="t-col t-score" aria-labelledby="sc-h">
            <div class="t-h">
              <h2 id="sc-h" class="h-3">
                How it&apos;s scored
                <span class="t-h-sub">support.ticket-score.v1</span>
              </h2>
            </div>

            <div class={verdictBoxClass}>
              <p class="verdict-h">
                <span
                  class={ft.score.resolved_correctly ? 'ok' : 'no'}
                  aria-hidden="true"
                />
                {verdictHeading}
                {isExample ? ' · example' : ''}
              </p>
              <p>{verdictDetail}</p>
            </div>

            <dl class="vs">
              <div>
                <dt>Known outcome · label</dt>
                <dd>
                  {ft.gold.gold} · {ft.gold.gold_sub}
                </dd>
              </div>
              <div>
                <dt>
                  Agent&apos;s final action{isExample ? ' · example' : ''}
                </dt>
                <dd data-untrusted-model-text="true">
                  {buildFinalActionSummary(ft)}
                </dd>
              </div>
            </dl>

            <ul class="checks" aria-label="Checks">
              {checks.map(([label, detail, pass]) => (
                <li key={label}>
                  <span
                    class={pass ? 'ok' : 'no'}
                    role="img"
                    aria-label={pass ? 'pass' : 'fail'}
                  />
                  <span>{label}</span>
                  <span class="mono">{detail}</span>
                </li>
              ))}
            </ul>

            <div class="meas" aria-label="Measurements">
              <div>
                <span>{isExample ? 'Agent turns' : 'Model turns'}</span>
                <span class="mono" data-fact="meas.turns">
                  {ft.trace.steps.length}
                  {isExample ? ' in this example' : ''}
                </span>
              </div>
              {isExample ? (
                <>
                  <div>
                    <span>Tokens in / out</span>
                    <span class="note">not applicable · example</span>
                  </div>
                  <div>
                    <span>Time to first token</span>
                    <span class="note">not applicable · example</span>
                  </div>
                  <div>
                    <span>Ticket wall time</span>
                    <span class="note">not applicable · example</span>
                  </div>
                </>
              ) : (
                <>
                  <div>
                    <span>Tool calls executed</span>
                    <span class="mono" data-fact="meas.tools">
                      {ft.trace.tool_events.length}
                    </span>
                  </div>
                  <div>
                    <span>Step 1 TTFT</span>
                    <span class="mono" data-fact="meas.ttft">
                      {step1TtftLabel}
                    </span>
                  </div>
                  <div>
                    <span>Model active time</span>
                    <span class="mono" data-fact="meas.active_seconds">
                      {activeSecondsLabel}
                    </span>
                  </div>
                </>
              )}
            </div>
          </aside>
        </div>
      </main>
    </PageShell>
  );
}

export function TraceApp(props: {
  dataset: ViewerDataset;
  initialTicketId?: string;
  initialSourceKey?: string;
}) {
  const { dataset, initialTicketId, initialSourceKey } = props;
  const initialResolved = resolveTraceTarget(
    dataset,
    initialTicketId,
    initialSourceKey,
  );

  const [ticketId, setTicketId] = useState<string>(initialResolved.ticketId);
  const [sourceKey, setSourceKey] = useState<string>(initialResolved.sourceKey);

  const resolved = useMemo(
    () => resolveTraceTarget(dataset, ticketId, sourceKey),
    [dataset, ticketId, sourceKey],
  );
  const ft = resolved.detail;
  const isExample = resolved.isExample;

  const steps = useMemo(
    () => buildSteps(ft, dataset.policy.threshold_display, isExample),
    [ft, dataset.policy.threshold_display, isExample],
  );
  const [currentStep, setCurrentStep] = useState<number>(steps.length);
  const [playing, setPlaying] = useState<boolean>(false);
  const [rawOpen, setRawOpen] = useState<boolean>(false);
  const [checkedBodies, setCheckedBodies] = useState<CheckedBody[]>([]);
  const [checkingBodies, setCheckingBodies] = useState<boolean>(false);
  const [rawError, setRawError] = useState<string | null>(null);

  useEffect(() => {
    setCurrentStep(steps.length);
    setPlaying(false);
    setCheckedBodies([]);
    setRawError(null);
  }, [resolved.ticketId, resolved.sourceKey, steps.length]);

  useEffect(() => {
    if (!playing) return;
    const reduced =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduced) {
      setCurrentStep(steps.length);
      setPlaying(false);
      return;
    }
    const timer = window.setInterval(() => {
      setCurrentStep((prev) => {
        if (prev >= steps.length) {
          setPlaying(false);
          return steps.length;
        }
        return prev + 1;
      });
    }, 650);
    return () => window.clearInterval(timer);
  }, [playing, steps.length]);

  useEffect(() => {
    if (!rawOpen) return;
    let cancelled = false;
    setCheckingBodies(true);
    setRawError(null);

    const filesToCheck: string[] = [];
    for (const s of ft.trace.steps) {
      filesToCheck.push(s.request_body.file);
      if (s.response_body?.file) {
        filesToCheck.push(s.response_body.file);
      }
    }
    const uniqueFiles = Array.from(new Set(filesToCheck));

    Promise.all(
      uniqueFiles.map(async (relFile): Promise<CheckedBody> => {
        const url = `${resolved.bundleDir}/${relFile}`;
        const res = await fetch(url);
        if (!res.ok) {
          throw new Error(`HTTP ${res.status} loading ${url}`);
        }
        const buf = new Uint8Array(await res.arrayBuffer());
        return verifyRawBodyBytes({
          relFile,
          bytes: buf,
          manifestFiles: resolved.manifestFiles,
        });
      }),
    )
      .then((items) => {
        if (!cancelled) {
          setCheckedBodies(items);
          setCheckingBodies(false);
          const mismatch = items.find((x) => x.verifiedBySubtle && !x.matches);
          if (mismatch) {
            setRawError(
              `Integrity failure on ${mismatch.file}: SHA-256 mismatch against filename stem.`,
            );
          }
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setCheckingBodies(false);
          setCheckedBodies([]);
          setRawError(`Raw body verification failed: ${String(err)}`);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [
    rawOpen,
    ft,
    resolved.ticketId,
    resolved.sourceKey,
    resolved.bundleDir,
    resolved.manifestFiles,
  ]);

  function syncHistory(nextTicket: string, nextSource: string) {
    if (typeof window !== 'undefined' && window.history?.replaceState) {
      window.history.replaceState(
        null,
        '',
        buildTraceUrl(nextTicket, nextSource, dataset.recorded_runs_present),
      );
    }
  }

  return (
    <TraceView
      dataset={dataset}
      ticketId={resolved.ticketId}
      sourceKey={resolved.sourceKey}
      currentStep={currentStep}
      playing={playing}
      checkedBodies={checkedBodies}
      checkingBodies={checkingBodies}
      rawError={rawError}
      onSelectTicket={(nextId) => {
        const nextResolved = resolveTraceTarget(dataset, nextId, sourceKey);
        setTicketId(nextResolved.ticketId);
        setSourceKey(nextResolved.sourceKey);
        syncHistory(nextResolved.ticketId, nextResolved.sourceKey);
      }}
      onSelectModel={(nextSource) => {
        const nextResolved = resolveTraceTarget(
          dataset,
          resolved.ticketId,
          nextSource,
        );
        setTicketId(nextResolved.ticketId);
        setSourceKey(nextResolved.sourceKey);
        syncHistory(nextResolved.ticketId, nextResolved.sourceKey);
      }}
      onSelectStep={(idx) => {
        setPlaying(false);
        setCurrentStep(idx);
      }}
      onPrevStep={() => {
        setPlaying(false);
        setCurrentStep((s) => Math.max(1, s - 1));
      }}
      onNextStep={() => {
        setPlaying(false);
        setCurrentStep((s) => Math.min(steps.length, s + 1));
      }}
      onTogglePlay={() => {
        if (playing) {
          setPlaying(false);
        } else {
          if (currentStep >= steps.length) setCurrentStep(1);
          setPlaying(true);
        }
      }}
      onOpenRawBodies={() => setRawOpen(true)}
    />
  );
}
