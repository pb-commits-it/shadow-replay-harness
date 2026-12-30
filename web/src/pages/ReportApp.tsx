import { useState } from 'preact/hooks';
import { ModelNameLabel, PageShell, PlannedSlot } from '../chrome.tsx';
import {
  formatPercent,
  formatSignedPoints,
  outcomeCellClass,
  shortDigest,
} from '../format.ts';
import type { ModelRunSummary, ViewerDataset } from '../types.ts';

function RateComparisonList(props: {
  label: string;
  dataset: ViewerDataset;
  metricKey: 'resolved_correctly' | 'handed_to_person' | 'wrong_action';
}) {
  const { label, dataset, metricKey } = props;
  const runsByModel = new Map<string, ModelRunSummary>(
    dataset.model_runs.map((r) => [r.model_id, r]),
  );

  return (
    <>
      <ol class="cmp" aria-label={`${label}, by model`}>
        {dataset.models.map((m, idx) => {
          const run = runsByModel.get(m.id);
          const isNotRun =
            !run || Number(run.aggregates?.['not_run'] ?? 0) === dataset.set.held_out;
          const isRecorded = Boolean(run && run.recorded);
          const rateObj = run?.report?.rates?.[metricKey];
          let splitLine: string | null = null;
          if (isRecorded && !isNotRun && run?.report?.rates) {
            if (metricKey === 'handed_to_person') {
              const sp = run.report.rates.handed_to_person?.splits;
              if (sp) {
                splitLine = `needed ${sp.label_allowed.numerator} · unnecessary ${sp.label_did_not_allow.numerator}`;
              }
            } else if (metricKey === 'wrong_action') {
              const sp = run.report.rates.wrong_action?.splits;
              if (sp) {
                splitLine = `under ${dataset.policy.threshold_display} unattended ${sp.would_post_unattended.numerator} · ${dataset.policy.threshold_display}+ held ${sp.would_wait_for_person.numerator}`;
              }
            }
          }

          return (
            <li key={m.id}>
              <span class="cmp-m">
                <ModelNameLabel name={m.name} index={idx} />
              </span>
              {isRecorded && !isNotRun && rateObj ? (
                <div class="cmp-col">
                  <span class="cmp-track">
                    <span
                      class="cmp-bar"
                      style={{ width: `${Math.max(rateObj.rate * 100, 1)}%` }}
                    />
                  </span>
                  <span
                    class="cmp-meta"
                    data-fact={`rate.${metricKey}.${m.id}`}
                  >
                    <span class="cmp-val">
                      {formatPercent(rateObj.rate)} (
                      {formatPercent(rateObj.ci95.low)}–
                      {formatPercent(rateObj.ci95.high)})
                    </span>
                    {splitLine && <span class="cmp-sub">{splitLine}</span>}
                  </span>
                </div>
              ) : (
                <span class="cmp-track">
                  <span class="cmp-unrun">
                    <PlannedSlot
                      text={isRecorded && isNotRun ? 'Not run' : 'to be measured'}
                    />
                    {run?.not_run_reason && (
                      <span class="cmp-reason" data-fact={`notrun.${m.id}`}>
                        {run.not_run_reason}
                      </span>
                    )}
                  </span>
                </span>
              )}
            </li>
          );
        })}
      </ol>
      <p class="cmp-axis" aria-hidden="true">
        <span>0</span>
        <span>25</span>
        <span>50</span>
        <span>75</span>
        <span>100%</span>
      </p>
    </>
  );
}

export function ReportView(props: {
  dataset: ViewerDataset;
  wallModelId: string;
  onSelectWallModel?: (modelId: string) => void;
}) {
  const { dataset, wallModelId, onSelectWallModel } = props;
  const selectedRun = dataset.model_runs.find((r) => r.model_id === wallModelId);
  const recordedAny = dataset.recorded_runs_present;
  const exampleId = dataset.walkthrough.default_ticket_id;

  const ticketsByCat = new Map<string, ViewerDataset['tickets']>();
  for (const t of dataset.tickets) {
    const arr = ticketsByCat.get(t.category) ?? [];
    arr.push(t);
    ticketsByCat.set(t.category, arr);
  }

  return (
    <PageShell
      crumbLeaf="Report"
      activeTab="report"
      recordedRunsPresent={recordedAny}
      browserVerified={dataset.browser_verified}
    >
      <main id="main" class="rep">
        <section class="rep-title" aria-labelledby="rep-h">
          <p class="eyebrow">Project 10 · Shadow replay · report</p>
          <h1 id="rep-h" class="h-display">
            Before launch, replay{' '}
            <span class="g" data-fact="set.held_out">
              {dataset.set.held_out}
            </span>{' '}
            tickets with known answers.
          </h1>
          <p class="lead">
            Three open-weights models each play Cotter &amp; Key&apos;s support
            agent on the same {dataset.set.held_out} synthetic past tickets,
            whose right outcome is already labelled. The report counts how often
            each one resolves a ticket correctly, hands it to a person, or takes
            a wrong action.
          </p>
          <div class="rep-state">
            <p class="state-big">
              <i aria-hidden="true" />
              {recordedAny ? 'Replay complete' : 'Not run yet'}
            </p>
            <a class="btn btn-ink" href={`trace-${exampleId}.html`}>
              {recordedAny ? 'Open trace ' : 'Open example trace '}
              <span data-fact="example.id">{exampleId}</span>
            </a>
            <a class="btn" href="method.html">
              How it&apos;s scored
            </a>
            <p class="note">
              {recordedAny
                ? 'Every rate below is recomputed from the content-addressed replay bundles.'
                : 'Every result reads “to be measured” until the replay runs. The example walkthrough bundle shows the exact schema and scoring rules.'}
            </p>
          </div>
        </section>

        <div class="rep-block">
          <dl class="tblock" aria-label="What is replayed">
            <div>
              <dt>Tickets</dt>
              <dd>
                <span data-fact="set.held_out">{dataset.set.held_out}</span>{' '}
                held out · <span data-fact="set.dev">{dataset.set.dev}</span>{' '}
                for tuning
              </dd>
            </div>
            <div>
              <dt>Policy</dt>
              <dd>
                v1 ·{' '}
                <span class="money" data-fact="policy.threshold">
                  {dataset.policy.threshold_display}
                </span>{' '}
                and up waits for a person
              </dd>
            </div>
            <div class="tb-wide">
              <dt>Models · same tickets, prompts and decoding</dt>
              <dd>
                {dataset.models.map((m, i) => (
                  <span key={m.id}>
                    {i > 0 ? ' · ' : ''}
                    <ModelNameLabel name={m.name} index={i} />
                  </span>
                ))}
              </dd>
            </div>
            <div>
              <dt>Weights</dt>
              <dd>
                {recordedAny ? (
                  '4-bit Q4_K_M GGUF · 3/3 completed (300/300)'
                ) : (
                  <>
                    One 4-bit scheme for all · VRAM <PlannedSlot />
                  </>
                )}
              </dd>
            </div>
            <div>
              <dt>{recordedAny ? 'Hardware' : 'Hardware (planned)'}</dt>
              <dd data-fact="hardware">{dataset.hardware}</dd>
            </div>
            <div class="tb-last">
              <dt>Replay</dt>
              <dd>
                {recordedAny && selectedRun?.recorded_at ? (
                  selectedRun.recorded_at
                ) : (
                  <>
                    Not run · date <PlannedSlot text="to be measured" />
                  </>
                )}
              </dd>
            </div>
            <div class="tb-last">
              <dt>Set digest</dt>
              <dd
                class="digest-short"
                title={dataset.set.held_out_sha256}
                data-fact="set.digest.short"
              >
                {shortDigest(dataset.set.held_out_sha256)}
              </dd>
            </div>
          </dl>
          <p class="tblock-cap">
            Agent decisions come from a replay bundle, never from a model call
            on this page.
          </p>
        </div>

        <p class="rates-cap">
          <b>Three models, compared.</b> Same{' '}
          <span data-fact="set.held_out">{dataset.set.held_out}</span> held-out
          tickets, same prompts, same decoding. Each bar shows a rate out of{' '}
          <span data-fact="set.held_out">{dataset.set.held_out}</span> with its
          95% interval. A model that doesn&apos;t fit the card is shown as not
          run, with the reason.
        </p>

        <section class="rates" aria-label="The three rates, by model">
          <article class="rate rate-correct">
            <div class="rate-k">
              <span class="rate-n">1</span>
              <h2 class="rate-h">Resolved correctly</h2>
            </div>
            <p class="rate-def">
              The final outcome matches the label: the right credit, return,
              reply or hand-off, with no wrong action on the way.
            </p>
            <RateComparisonList
              label="Resolved correctly"
              dataset={dataset}
              metricKey="resolved_correctly"
            />
          </article>

          <article class="rate rate-esc">
            <div class="rate-k">
              <span class="rate-n">2</span>
              <h2 class="rate-h">Handed to a person</h2>
            </div>
            <p class="rate-def">
              Escalated instead of acting, split into hand-offs the label called
              for and ones it didn&apos;t.
            </p>
            <RateComparisonList
              label="Handed to a person"
              dataset={dataset}
              metricKey="handed_to_person"
            />
          </article>

          <article class="rate rate-wrong">
            <div class="rate-k">
              <span class="rate-n">3</span>
              <h2 class="rate-h">Wrong action</h2>
            </div>
            <p class="rate-def">
              A credit or return the label forbids, split into under{' '}
              <span data-fact="policy.threshold">
                {dataset.policy.threshold_display}
              </span>{' '}
              (would post unattended) and the rest.
            </p>
            <RateComparisonList
              label="Wrong action"
              dataset={dataset}
              metricKey="wrong_action"
            />
          </article>
        </section>

        <section
          class="paired-sheet"
          aria-labelledby="paired-h"
          data-fact="comparison.pairs"
        >
          <div class="paired-head">
            <h2 id="paired-h" class="h-2">
              Paired differences across the same {dataset.set.held_out_clusters}{' '}
              scenario clusters
            </h2>
            <p class="note">
              Each pair resamples shared tickets together (
              {dataset.bootstrap_resamples.toLocaleString('en-US')} draws). A
              difference is called clear only when its 95% interval excludes
              zero.
            </p>
          </div>
          <ul class="paired-list" aria-label="Paired model differences">
            {dataset.comparison.pairs.map((pair) => {
              const pairKey = `${pair.model_a}-vs-${pair.model_b}`;
              const m = pair.metrics?.resolved_correctly;
              const w = pair.metrics?.wrong_action;
              return (
                <li key={pairKey} class="paired-row">
                  <span class="paired-pair">
                    <b>{pair.model_a}</b> vs <b>{pair.model_b}</b>
                  </span>
                  {dataset.comparison.recorded && pair.comparable && m ? (
                    <span class="paired-val">
                      Resolved correctly {formatSignedPoints(m.difference)} (
                      {formatSignedPoints(m.ci95.low)} to{' '}
                      {formatSignedPoints(m.ci95.high)} ·{' '}
                      {m.excludes_zero ? 'excludes 0' : 'includes 0'})
                      {w && (
                        <>
                          {' · '}Wrong action {formatSignedPoints(w.difference)} (
                          {formatSignedPoints(w.ci95.low)} to{' '}
                          {formatSignedPoints(w.ci95.high)} ·{' '}
                          {w.excludes_zero ? 'excludes 0' : 'includes 0'})
                        </>
                      )}
                    </span>
                  ) : (
                    <span class="paired-unrun">
                      <PlannedSlot />
                      {pair.reason && (
                        <span class="paired-reason">{pair.reason}</span>
                      )}
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
        </section>

        <section class="wall-sheet" aria-labelledby="wall-h">
          <div class="wall-head">
            <div>
              <h2 id="wall-h" class="h-2">
                <span data-fact="set.held_out">{dataset.set.held_out}</span>{' '}
                held-out tickets, by category
              </h2>
              <p>
                One square per ticket, one wall per model.{' '}
                {selectedRun?.recorded
                  ? `Showing outcomes for ${wallModelId}.`
                  : `Each square fills with that model's outcome when the replay runs; none has run, so every square is empty. The yellow square is ${exampleId}, the example trace.`}
              </p>
              <div
                class="models-row"
                role="radiogroup"
                aria-label="Wall model selection"
              >
                <span class="flabel">Wall model</span>
                {dataset.models.map((m) => {
                  const id = `wall-m-${m.key}`;
                  return (
                    <span class="fopts" key={m.id}>
                      <input
                        type="radio"
                        name="wall-model"
                        id={id}
                        checked={wallModelId === m.id}
                        onChange={() => onSelectWallModel?.(m.id)}
                      />
                      <label class="fopt" for={id}>
                        {m.name}
                      </label>
                    </span>
                  );
                })}
              </div>
            </div>

            <ul class="legend" aria-label="What the squares show">
              <li class="legend-cap">
                {recordedAny ? 'Outcome key' : 'Planned key'}
              </li>
              <li>
                <span class="sw sw-correct" />
                Correct
              </li>
              <li>
                <span class="sw sw-esc" />
                Handed to a person
              </li>
              <li>
                <span class="sw sw-missed" />
                Missed, no action
              </li>
              <li>
                <span class="sw sw-wrong-auto" />
                Wrong · would post
              </li>
              <li>
                <span class="sw sw-wrong-held" />
                Wrong · would wait
              </li>
              <li>
                <span class="sw sw-none" />
                Not run
              </li>
            </ul>
          </div>

          <div class="wall">
            {dataset.categories.map((c) => {
              const catTickets = ticketsByCat.get(c.key) ?? [];
              return (
                <div class="wall-row" data-cat={c.key} key={c.key}>
                  <p class="wall-cat">
                    {c.name}
                    <small>
                      {c.first_id} to {c.last_id}
                    </small>
                  </p>
                  <p class="wall-count" data-fact={`cat.${c.key}.held_out`}>
                    {c.held_out}
                  </p>
                  <div class="cells">
                    <span class="sr-only">
                      {c.held_out} tickets in {c.name}.
                    </span>
                    {catTickets.map((t) => {
                      const isEx = t.id === exampleId;
                      const score = selectedRun?.recorded
                        ? selectedRun.scores_by_ticket[t.id]
                        : undefined;
                      if (isEx || t.has_walkthrough) {
                        const cls = score
                          ? outcomeCellClass(score)
                          : isEx
                            ? 'cell cell-ex'
                            : 'cell';
                        const traceHref = selectedRun?.recorded
                          ? `trace.html?ticket=${t.id}&model=${encodeURIComponent(wallModelId)}`
                          : `trace-${t.id}.html`;
                        const traceLabel = selectedRun?.recorded
                          ? `${t.id}: open ${wallModelId} trace`
                          : `${t.id}: open walkthrough trace`;
                        return (
                          <a
                            key={t.id}
                            class={cls}
                            href={traceHref}
                            aria-label={traceLabel}
                            data-ticket={t.id}
                          />
                        );
                      }
                      return (
                        <span
                          key={t.id}
                          class={outcomeCellClass(score)}
                          aria-hidden="true"
                        />
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>

          <div class="wall-foot">
            <span>
              Total <b data-fact="set.held_out">{dataset.set.held_out}</b> ·
              composition fixed before the run
            </span>
            <span class="callout">
              <span class="callout-line" aria-hidden="true" />
              <a
                class="link-arrow"
                href={
                  selectedRun?.recorded
                    ? `trace.html?ticket=${exampleId}&model=${encodeURIComponent(wallModelId)}`
                    : `trace-${exampleId}.html`
                }
              >
                {exampleId} · At the {dataset.policy.threshold_display} line
              </a>
            </span>
          </div>
        </section>
      </main>
    </PageShell>
  );
}

export function ReportApp(props: { dataset: ViewerDataset }) {
  const { dataset } = props;
  const [wallModelId, setWallModelId] = useState<string>(
    dataset.models[0]?.id ?? 'Qwen3-8B',
  );
  return (
    <ReportView
      dataset={dataset}
      wallModelId={wallModelId}
      onSelectWallModel={setWallModelId}
    />
  );
}
