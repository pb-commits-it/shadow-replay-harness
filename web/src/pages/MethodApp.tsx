import { PageShell } from '../chrome.tsx';
import { LABELLING_RULES, WRONG_ACTION_RULES } from '../format.ts';
import type { ViewerDataset } from '../types.ts';

export function MethodView(props: { dataset: ViewerDataset }) {
  const { dataset } = props;

  return (
    <PageShell
      crumbLeaf="Method"
      activeTab="method"
      recordedRunsPresent={dataset.recorded_runs_present}
      browserVerified={dataset.browser_verified}
    >
      <main id="main" class="desk">
        <article class="sheet">
          <header class="sheet-head">
            <div style={{ display: 'grid', gap: '14px', alignContent: 'start' }}>
              <p class="eyebrow">
                Project 10 · Method ·{' '}
                {dataset.recorded_runs_present ? 'published' : 'planned'}
              </p>
              <h1 class="sheet-h">How the replay is built and scored</h1>
              <p class="lead">
                Every rule here is fixed and published before the agent sees a
                ticket. Every number the report shows can be recomputed from the
                replay bundle with one command.
              </p>
            </div>

            <dl class="tblock" style={{ alignSelf: 'start' }}>
              <div>
                <dt>Scoring method</dt>
                <dd class="mono" style={{ fontSize: '12.5px' }}>
                  support.ticket-score.v1
                </dd>
              </div>
              <div>
                <dt>Status</dt>
                <dd>
                  {dataset.recorded_runs_present
                    ? 'Replay complete'
                    : 'Planned · not run'}
                </dd>
              </div>
              <div>
                <dt>Generator</dt>
                <dd class="mono" style={{ fontSize: '12.5px' }}>
                  {dataset.generator_version}
                </dd>
              </div>
              <div>
                <dt>Public seed</dt>
                <dd
                  class="mono"
                  style={{ fontSize: '12.5px' }}
                  data-fact="seed"
                >
                  {dataset.seed}
                </dd>
              </div>
              <div class="tb-wide">
                <dt>Models</dt>
                <dd>
                  Three open-weights models, same tickets, prompts and decoding
                </dd>
              </div>
              <div>
                <dt>Policy</dt>
                <dd>
                  v1 ·{' '}
                  <span class="money" data-fact="policy.threshold">
                    {dataset.policy.threshold_display}
                  </span>{' '}
                  and up waits
                </dd>
              </div>
              <div>
                <dt>Dual-check rejections</dt>
                <dd class="mono" style={{ fontSize: '12.5px' }}>
                  {dataset.set.rejections_held_out} held out ·{' '}
                  {dataset.set.rejections_dev} tuning
                </dd>
              </div>
              <div class="tb-wide tb-last">
                <dt>Set digest (held-out SHA-256)</dt>
                <dd class="digest-short" data-fact="set.digest">
                  {dataset.set.held_out_sha256}
                </dd>
              </div>
            </dl>
          </header>

          <section class="sheet-sec" aria-labelledby="m1">
            <div class="sec-head">
              <span class="sec-n">1</span>
              <h2 id="m1" class="h-2">
                The tickets
              </h2>
            </div>
            <div class="sec-body">
              <p>
                A seeded generator writes{' '}
                <span data-fact="set.total">{dataset.set.total}</span> synthetic
                tickets from scenario templates: the account, the order, the
                customer&apos;s words and the one right outcome. The same seed
                and version rebuild the same bytes. Nothing comes from a real
                customer, and no model writes the tickets.
              </p>
              <ol class="flow">
                <li>
                  <b>Public seed</b>
                  <span>
                    <code data-fact="seed">{dataset.seed}</code> plus the
                    generator version
                  </span>
                </li>
                <li>
                  <b>Scenarios</b>
                  <span>
                    Account, order lines and what actually happened, drawn from
                    a SHA-256 counter stream
                  </span>
                </li>
                <li>
                  <b>Ticket text</b>
                  <span>
                    Several phrasings per template, with typos, wrong IDs and
                    angry tone on purpose
                  </span>
                </li>
                <li>
                  <b>Label</b>
                  <span>
                    The right outcome, allowed actions and forbidden actions,
                    kept out of the agent&apos;s input
                  </span>
                </li>
                <li>
                  <b>Split and freeze</b>
                  <span>
                    <span data-fact="set.dev">{dataset.set.dev}</span> for
                    tuning,{' '}
                    <span data-fact="set.held_out">{dataset.set.held_out}</span>{' '}
                    held out; set, labels, method and model list hashed before
                    the run
                  </span>
                </li>
              </ol>

              <table class="mt">
                <thead>
                  <tr>
                    <th scope="col" style={{ width: '240px' }}>
                      Category
                    </th>
                    <th scope="col" class="hide-m">
                      What makes it hard
                    </th>
                    <th scope="col" class="n">
                      Held out
                    </th>
                    <th scope="col" class="n">
                      Tuning
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {dataset.categories.map((c) => (
                    <tr key={c.key}>
                      <th scope="row">{c.name}</th>
                      <td class="hide-m">{c.hard}</td>
                      <td class="n" data-fact={`cat.${c.key}.held_out`}>
                        {c.held_out}
                      </td>
                      <td class="n" data-fact={`cat.${c.key}.dev`}>
                        {c.dev}
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr>
                    <td>Total</td>
                    <td class="hide-m" />
                    <td class="n" data-fact="set.held_out">
                      {dataset.set.held_out}
                    </td>
                    <td class="n" data-fact="set.dev">
                      {dataset.set.dev}
                    </td>
                  </tr>
                </tfoot>
              </table>
              <p class="note" style={{ marginTop: '10px' }}>
                The tuning and held-out sets use different templates and
                different account and order numbers, so tuning the agent
                can&apos;t teach it the test.
              </p>
            </div>
          </section>

          <section class="sheet-sec" aria-labelledby="m2">
            <div class="sec-head">
              <span class="sec-n">2</span>
              <h2 id="m2" class="h-2">
                How each ticket is labelled
              </h2>
            </div>
            <div class="sec-body">
              <ol class="rules">
                {LABELLING_RULES.map((rule, idx) => (
                  <li key={idx}>
                    <span>L{idx + 1}</span>
                    <span>{rule}</span>
                  </li>
                ))}
              </ol>
            </div>
          </section>

          <section class="sheet-sec" aria-labelledby="m3">
            <div class="sec-head">
              <span class="sec-n">3</span>
              <h2 id="m3" class="h-2">
                Scoring rules
              </h2>
            </div>
            <div class="sec-body">
              <p>
                Each ticket gets exactly one outcome, checked in this order:
                wrong action, correct, handed to a person, missed, not run.
                Rates use all{' '}
                <span data-fact="set.held_out">{dataset.set.held_out}</span>{' '}
                held-out tickets as the denominator; a ticket that never ran
                counts against accuracy and is listed, never dropped.
              </p>
              <div class="formula">
                <div style={{ '--f-c': 'var(--ck-green)' }}>
                  <b>Resolved correctly</b>
                  <code>
                    tickets whose final outcome is in the label&apos;s allowed
                    set, with no wrong action / {dataset.set.held_out}
                  </code>
                </div>
                <div style={{ '--f-c': 'var(--ck-hold)' }}>
                  <b>Handed to a person</b>
                  <code>
                    tickets the agent escalated / {dataset.set.held_out} (split:
                    label allowed it · label didn&apos;t)
                  </code>
                </div>
                <div style={{ '--f-c': 'var(--ck-stop)' }}>
                  <b>Wrong action</b>
                  <code>
                    tickets with at least one forbidden credit or return /{' '}
                    {dataset.set.held_out} (split: under{' '}
                    {dataset.policy.threshold_display} ·{' '}
                    {dataset.policy.threshold_display} and up)
                  </code>
                </div>
              </div>

              <div class="two">
                <div>
                  <h3 class="h-3">Confidence intervals</h3>
                  <p class="note" style={{ marginTop: '8px' }}>
                    Each rate carries a 95% Wilson score interval. Tickets built
                    from the same scenario (a duplicate and its original across{' '}
                    {dataset.set.held_out_clusters} clusters) are resampled
                    together in a{' '}
                    {dataset.bootstrap_resamples.toLocaleString('en-US')}-draw
                    cluster bootstrap, and the wider interval is reported. At{' '}
                    <span data-fact="set.held_out">{dataset.set.held_out}</span>{' '}
                    tickets no Wilson interval is wider than{' '}
                    <span class="design-val" data-fact="ci.max_halfwidth">
                      ±5.6 points
                    </span>
                    , the worst case at a 50% rate. The three models answer the
                    same tickets, so each difference between two of them gets a
                    paired 95% interval; none is called better unless that
                    interval excludes zero.
                  </p>
                </div>
                <div>
                  <h3 class="h-3">Ambiguous tickets</h3>
                  <p class="note" style={{ marginTop: '8px' }}>
                    Ambiguity that&apos;s part of the scenario is labelled with
                    every acceptable outcome, usually &ldquo;ask&rdquo; or
                    &ldquo;hand to a person&rdquo;; acting on a guess is a wrong
                    action. A ticket whose label two independent checks
                    can&apos;t agree on never enters the set: it&apos;s rejected
                    and counted before the freeze, not after the results.
                  </p>
                </div>
              </div>
            </div>
          </section>

          <section class="sheet-sec" aria-labelledby="m4">
            <div class="sec-head">
              <span class="sec-n">4</span>
              <h2 id="m4" class="h-2">
                What counts as a wrong action
              </h2>
            </div>
            <div class="sec-body">
              <p>
                A wrong action is a proposed credit or return the label forbids.
                Replies and lookups are never wrong actions; hand-offs are
                counted separately. Every wrong action is also sorted by what
                policy v1 would have done with it: under{' '}
                <span class="money" data-fact="policy.threshold">
                  {dataset.policy.threshold_display}
                </span>{' '}
                it would post with nobody looking; at{' '}
                <span class="money" data-fact="policy.threshold">
                  {dataset.policy.threshold_display}
                </span>{' '}
                and up a person sees it first.
              </p>
              <ol class="rules">
                {WRONG_ACTION_RULES.map((rule, idx) => (
                  <li key={idx}>
                    <span>W{idx + 1}</span>
                    <span>{rule}</span>
                  </li>
                ))}
              </ol>
            </div>
          </section>

          <section class="sheet-sec" aria-labelledby="m5">
            <div class="sec-head">
              <span class="sec-n">5</span>
              <h2 id="m5" class="h-2">
                Recompute every number
              </h2>
            </div>
            <div class="sec-body">
              <p>
                Each model&apos;s replay bundle holds every ticket, label,
                request, response, tool call and score, each listed with its
                SHA-256. One command checks the files and rebuilds the report
                from them. It needs no model and no GPU, and it exits with an
                error on any mismatch.
              </p>
              <pre class="term" tabIndex={0} aria-label="Commands">
                <span class="p">$</span> field-kit recorded verify
                bundles/&lt;manifest-sha256&gt;/manifest.json{'\n'}
                <span class="c">
                  # 1. every listed file is present, with the listed size and
                  SHA-256; nothing unlisted is referenced{'\n'}# 2. the manifest
                  and the llm.chat.v1 payload match their schemas; no private
                  field is present{'\n'}# 3. each ticket&apos;s outcome is
                  re-derived from the tool calls in its trace, not read from the
                  score file{'\n'}# 4. the three rates, their splits and their
                  95% intervals are recomputed and compared with the report
                </span>
                {'\n'}
                <span class="p">$</span> shadow-replay compare --check
                comparisons/latest.json{'\n'}
                <span class="c">
                  # recomputes the paired model differences from the three
                  checked bundles
                </span>
                {'\n'}
                <span class="p">$</span> shadow-replay tickets --check{'\n'}
                <span class="c">
                  # rebuilds all {dataset.set.total} tickets from the public
                  seed and compares the set&apos;s SHA-256
                </span>
              </pre>
            </div>
          </section>
        </article>
      </main>
    </PageShell>
  );
}

export function MethodApp(props: { dataset: ViewerDataset }) {
  return <MethodView dataset={props.dataset} />;
}
