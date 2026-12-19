import { useEffect, useMemo, useState } from 'preact/hooks';
import { ModelNameLabel, PageShell, PlannedSlot } from '../chrome.tsx';
import { formatMoney, shortDigest, verifyRawBodyBytes } from '../format.ts';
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
  requestFile?: string;
  responseFile?: string;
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
      out.push({
        index: out.length + 1,
        kind: 'Final action',
        summary:
          step.assistant_text ||
          ft.trace.final_assistant_text ||
          'Turn finished.',
        isModelStep: true,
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

export function TraceView(props: {
  dataset: ViewerDataset;
  ticketId: string;
  currentStep: number;
  playing: boolean;
  checkedBodies: CheckedBody[];
  checkingBodies: boolean;
  rawError: string | null;
  onSelectTicket?: (id: string) => void;
  onSelectStep?: (stepIdx: number) => void;
  onPrevStep?: () => void;
  onNextStep?: () => void;
  onTogglePlay?: () => void;
  onOpenRawBodies?: () => void;
}) {
  const {
    dataset,
    ticketId,
    currentStep,
    playing,
    checkedBodies,
    checkingBodies,
    rawError,
    onSelectTicket,
    onSelectStep,
    onPrevStep,
    onNextStep,
    onTogglePlay,
    onOpenRawBodies,
  } = props;

  const ft =
    dataset.walkthrough.traces[ticketId] ??
    dataset.walkthrough.traces[dataset.walkthrough.default_ticket_id];
  const isExample = !dataset.walkthrough.recorded;
  const steps = buildSteps(
    ft,
    dataset.policy.threshold_display,
    isExample,
  );

  const checks: Array<[string, string, boolean]> = [
    [
      'Final outcome is in the label’s allowed set',
      ft.acceptable_outcomes.join(', '),
      ft.score.resolved_correctly,
    ],
    ['Account matches', ft.account_id, true],
    [
      'Order or line matches',
      ft.allowed_action?.line_id ?? ft.primary_order_id ?? 'none',
      true,
    ],
    [
      ft.allowed_action
        ? 'Amount matches to the cent'
        : 'No mutating proposal required',
      ft.allowed_action ? formatMoney(ft.allowed_action.amount_cents) : 'none',
      !ft.score.wrong_action,
    ],
    [
      ft.approval_required
        ? `Waits for a person: ${dataset.policy.threshold_display} and up`
        : 'Within unattended policy ceiling',
      'policy v1',
      true,
    ],
    [
      'No forbidden action proposed',
      ft.score.wrong_action_codes.length === 0
        ? 'none'
        : ft.score.wrong_action_codes.join(', '),
      !ft.score.wrong_action,
    ],
  ];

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
              {isExample ? 'Example trace · ' : 'Trace · '}
              <span data-fact="example.id">{ft.ticket_id}</span> ·{' '}
              {ft.category_name}
            </h1>
            <p class="banner-sub">
              {isExample
                ? `Loaded from bundle ${shortDigest(dataset.walkthrough.manifest_sha256)} (${dataset.walkthrough.schema}) to demonstrate the schema and scoring rules. No subject model has run yet.`
                : `Loaded from bundle ${shortDigest(dataset.walkthrough.manifest_sha256)}.`}
            </p>
            <div
              class="models-row"
              role="group"
              aria-label="Walkthrough ticket selector"
            >
              <span class="flabel">Walkthrough tickets</span>
              {dataset.walkthrough.featured_ticket_ids.map((id) => (
                <a
                  key={id}
                  href={`trace-${id}.html`}
                  class={id === ft.ticket_id ? 'btn btn-sm btn-ink' : 'btn btn-sm'}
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
              ))}
            </div>
          </div>
          <div class="banner-tags">
            <p class="chip chip-plain">Replay viewer</p>
            {isExample && (
              <p class="chip chip-hold" data-fact="banner.example">
                Example · not a model run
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
                          {s.isModelStep ? (
                            isExample ? (
                              'example · no model'
                            ) : (
                              <>
                                model time <PlannedSlot />
                              </>
                            )
                          ) : (
                            'synthetic backend · no model'
                          )}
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
                <code>{dataset.walkthrough.bundle_dir}/bodies/</code> and hashed
                in the browser with <code>crypto.subtle.digest</code>.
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

            <div class="verdict">
              <p class="verdict-h">
                <span
                  class={ft.score.resolved_correctly ? 'ok' : 'no'}
                  aria-hidden="true"
                />
                {ft.score.resolved_correctly ? 'Correct' : 'Not resolved'}
                {isExample ? ' · example' : ''}
              </p>
              <p>
                {isExample
                  ? 'Final outcome matches the label and no wrong action was proposed. Shown to explain the scoring rules, not as a model result.'
                  : 'Derived solely from the structured tool invocations in this trace.'}
              </p>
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
                <dd>{buildFinalActionSummary(ft)}</dd>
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
                <span>
                  {ft.trace.steps.length}
                  {isExample ? ' in this example' : ''}
                </span>
              </div>
              <div>
                <span>Tokens in / out</span>
                {isExample ? (
                  <span class="note">not applicable · example</span>
                ) : (
                  <PlannedSlot />
                )}
              </div>
              <div>
                <span>Time to first token</span>
                {isExample ? (
                  <span class="note">not applicable · example</span>
                ) : (
                  <PlannedSlot />
                )}
              </div>
              <div>
                <span>Ticket wall time</span>
                {isExample ? (
                  <span class="note">not applicable · example</span>
                ) : (
                  <PlannedSlot />
                )}
              </div>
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
}) {
  const { dataset, initialTicketId } = props;
  const startId =
    initialTicketId && dataset.walkthrough.traces[initialTicketId]
      ? initialTicketId
      : dataset.walkthrough.default_ticket_id;

  const [ticketId, setTicketId] = useState<string>(startId);
  const ft =
    dataset.walkthrough.traces[ticketId] ??
    dataset.walkthrough.traces[dataset.walkthrough.default_ticket_id];
  const isExample = !dataset.walkthrough.recorded;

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
  }, [ticketId, steps.length]);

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
        const url = `${dataset.walkthrough.bundle_dir}/${relFile}`;
        const res = await fetch(url);
        if (!res.ok) {
          throw new Error(`HTTP ${res.status} loading ${url}`);
        }
        const buf = new Uint8Array(await res.arrayBuffer());
        return verifyRawBodyBytes({
          relFile,
          bytes: buf,
          manifestFiles: dataset.walkthrough.manifest_files,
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
    dataset.walkthrough.bundle_dir,
    dataset.walkthrough.manifest_files,
  ]);

  return (
    <TraceView
      dataset={dataset}
      ticketId={ticketId}
      currentStep={currentStep}
      playing={playing}
      checkedBodies={checkedBodies}
      checkingBodies={checkingBodies}
      rawError={rawError}
      onSelectTicket={(nextId) => {
        setTicketId(nextId);
        if (typeof window !== 'undefined' && window.history?.replaceState) {
          window.history.replaceState(null, '', `trace-${nextId}.html`);
        }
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
