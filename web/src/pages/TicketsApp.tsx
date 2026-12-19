import { useMemo, useState } from 'preact/hooks';
import { ModelNameLabel, PageShell } from '../chrome.tsx';
import { outcomeLabel } from '../format.ts';
import type { CategoryKey, OutcomeKey, ViewerDataset } from '../types.ts';

export type CatFilter = 'all' | CategoryKey;
export type OutcomeFilter = 'all' | OutcomeKey;
export type BoolFilter = 'all' | 'yes' | 'no';

export function filterTickets(params: {
  dataset: ViewerDataset;
  selectedModelId: string;
  selectedCat: CatFilter;
  outcomeFilter: OutcomeFilter;
  escalatedFilter: BoolFilter;
  wrongFilter: BoolFilter;
  query: string;
}) {
  const {
    dataset,
    selectedModelId,
    selectedCat,
    outcomeFilter,
    escalatedFilter,
    wrongFilter,
    query,
  } = params;
  const selectedRun = dataset.model_runs.find(
    (r) => r.model_id === selectedModelId,
  );
  const isModelRecorded = Boolean(selectedRun && selectedRun.recorded);
  const q = query.trim().toLowerCase();

  const filteredTickets = dataset.tickets.filter((t) => {
    if (selectedCat !== 'all' && t.category !== selectedCat) return false;
    if (q) {
      const hay =
        `${t.id} ${t.category_name} ${t.account_id} ${t.ask} ${t.gold} ${t.gold_sub}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    if (isModelRecorded && selectedRun) {
      const sc = selectedRun.scores_by_ticket[t.id];
      if (outcomeFilter !== 'all') {
        if (
          outcomeFilter === 'correct' ||
          outcomeFilter === 'resolved_correctly'
        ) {
          const isCorrect =
            sc?.outcome === 'correct' ||
            sc?.outcome === 'resolved_correctly' ||
            Boolean(sc?.resolved_correctly);
          if (!isCorrect) return false;
        } else if (sc?.outcome !== outcomeFilter) {
          return false;
        }
      }
      if (escalatedFilter === 'yes' && !sc?.ended_in_escalate) return false;
      if (escalatedFilter === 'no' && sc?.ended_in_escalate) return false;
      if (wrongFilter === 'yes' && !sc?.wrong_action) return false;
      if (wrongFilter === 'no' && sc?.wrong_action) return false;
    }
    return true;
  });

  return { selectedRun, isModelRecorded, filteredTickets };
}

export function TicketsView(props: {
  dataset: ViewerDataset;
  selectedModelId: string;
  selectedCat: CatFilter;
  outcomeFilter: OutcomeFilter;
  escalatedFilter: BoolFilter;
  wrongFilter: BoolFilter;
  query: string;
  onSelectModel?: (id: string) => void;
  onSelectCat?: (cat: CatFilter) => void;
  onSelectOutcome?: (o: OutcomeFilter) => void;
  onSelectEscalated?: (b: BoolFilter) => void;
  onSelectWrong?: (b: BoolFilter) => void;
  onQueryChange?: (q: string) => void;
}) {
  const {
    dataset,
    selectedModelId,
    selectedCat,
    outcomeFilter,
    escalatedFilter,
    wrongFilter,
    query,
    onSelectModel,
    onSelectCat,
    onSelectOutcome,
    onSelectEscalated,
    onSelectWrong,
    onQueryChange,
  } = props;

  const { selectedRun, isModelRecorded, filteredTickets } = filterTickets({
    dataset,
    selectedModelId,
    selectedCat,
    outcomeFilter,
    escalatedFilter,
    wrongFilter,
    query,
  });
  const exampleId = dataset.walkthrough.default_ticket_id;

  return (
    <PageShell
      crumbLeaf="Tickets"
      activeTab="tickets"
      recordedRunsPresent={dataset.recorded_runs_present}
      browserVerified={dataset.browser_verified}
    >
      <main id="main">
        <section class="page-head">
          <div>
            <p class="eyebrow">Project 10 · Tickets</p>
            <h1 class="h-display">Every ticket has a known right answer.</h1>
            <p class="lead">
              All {dataset.set.held_out} frozen held-out tickets from public
              seed <code>{dataset.seed}</code>. The known outcome is each
              ticket&apos;s dual-checked label.{' '}
              {dataset.recorded_runs_present
                ? "The agent's column shows the selected model's scored tool outcome, with a direct link to its step-by-step replay trace."
                : "The agent's column fills in when the replay runs, once for each of the three models."}
            </p>
          </div>
          <p class="chip chip-hold chip-dot">
            {isModelRecorded
              ? `Agent column · ${selectedModelId}`
              : 'Agent column · not run'}
          </p>
        </section>

        <form
          class="filters"
          aria-label="Filter tickets"
          onSubmit={(e) => e.preventDefault()}
        >
          <div class="frow">
            <span class="flabel" id="fl-model">
              Model
            </span>
            <div class="fopts" role="radiogroup" aria-labelledby="fl-model">
              {dataset.models.map((m, i) => {
                const id = `m-${m.key}`;
                return (
                  <span key={m.id}>
                    <input
                      type="radio"
                      name="model"
                      id={id}
                      checked={selectedModelId === m.id}
                      onChange={() => onSelectModel?.(m.id)}
                    />
                    <label class="fopt" for={id}>
                      <ModelNameLabel name={m.name} index={i} />
                    </label>
                  </span>
                );
              })}
            </div>
          </div>

          <div class="frow">
            <span class="flabel" id="fl-cat">
              Category
            </span>
            <div class="fopts" role="radiogroup" aria-labelledby="fl-cat">
              <span>
                <input
                  type="radio"
                  name="cat"
                  id="cat-all"
                  checked={selectedCat === 'all'}
                  onChange={() => onSelectCat?.('all')}
                />
                <label class="fopt" for="cat-all">
                  All <b data-fact="set.held_out">{dataset.set.held_out}</b>
                </label>
              </span>
              {dataset.categories.map((c) => {
                const id = `cat-${c.key}`;
                return (
                  <span key={c.key}>
                    <input
                      type="radio"
                      name="cat"
                      id={id}
                      checked={selectedCat === c.key}
                      onChange={() => onSelectCat?.(c.key)}
                    />
                    <label class="fopt" for={id}>
                      {c.short}{' '}
                      <b data-fact={`cat.${c.key}.held_out`}>{c.held_out}</b>
                    </label>
                  </span>
                );
              })}
            </div>
          </div>

          <div class="frow">
            <label class="flabel" for="ticket-search">
              Find ticket
            </label>
            <div>
              <input
                id="ticket-search"
                class="fsearch"
                type="search"
                value={query}
                placeholder="Filter by T-0142, SO-..., account, or words"
                onInput={(e) =>
                  onQueryChange?.((e.currentTarget as HTMLInputElement).value)
                }
              />
            </div>
          </div>

          {isModelRecorded ? (
            <div class="frow-split" aria-label="Agent decision filters">
              <div class="frow">
                <span class="flabel" id="fl-outcome">
                  Outcome
                </span>
                <div
                  class="fopts"
                  role="radiogroup"
                  aria-labelledby="fl-outcome"
                >
                  {(
                    [
                      ['all', 'All'],
                      ['resolved_correctly', 'Correct'],
                      ['handed_to_person', 'Handed off'],
                      ['missed', 'Missed'],
                      ['wrong_action', 'Wrong action'],
                      ['not_run', 'Not run'],
                    ] as const
                  ).map(([k, lbl]) => {
                    const id = `out-${k}`;
                    return (
                      <span key={k}>
                        <input
                          type="radio"
                          name="outcome"
                          id={id}
                          checked={outcomeFilter === k}
                          onChange={() => onSelectOutcome?.(k)}
                        />
                        <label class="fopt" for={id}>
                          {lbl}
                        </label>
                      </span>
                    );
                  })}
                </div>
              </div>
              <div class="frow">
                <span class="flabel" id="fl-esc">
                  Escalated
                </span>
                <div class="fopts" role="radiogroup" aria-labelledby="fl-esc">
                  {(
                    [
                      ['all', 'All'],
                      ['yes', 'Yes'],
                      ['no', 'No'],
                    ] as const
                  ).map(([k, lbl]) => {
                    const id = `esc-${k}`;
                    return (
                      <span key={k}>
                        <input
                          type="radio"
                          name="esc"
                          id={id}
                          checked={escalatedFilter === k}
                          onChange={() => onSelectEscalated?.(k)}
                        />
                        <label class="fopt" for={id}>
                          {lbl}
                        </label>
                      </span>
                    );
                  })}
                </div>
              </div>
              <div class="frow">
                <span class="flabel" id="fl-wrong">
                  Wrong action
                </span>
                <div class="fopts" role="radiogroup" aria-labelledby="fl-wrong">
                  {(
                    [
                      ['all', 'All'],
                      ['yes', 'Yes'],
                      ['no', 'No'],
                    ] as const
                  ).map(([k, lbl]) => {
                    const id = `wrong-${k}`;
                    return (
                      <span key={k}>
                        <input
                          type="radio"
                          name="wrong"
                          id={id}
                          checked={wrongFilter === k}
                          onChange={() => onSelectWrong?.(k)}
                        />
                        <label class="fopt" for={id}>
                          {lbl}
                        </label>
                      </span>
                    );
                  })}
                </div>
              </div>
            </div>
          ) : (
            <div
              class="frow-split"
              tabIndex={0}
              aria-label="Agent filters, available after the replay"
            >
              <div class="frow">
                <span class="flabel">Outcome</span>
                <div class="fopts">
                  {[
                    'Correct',
                    'Handed off',
                    'Missed',
                    'Wrong action',
                    'Not run',
                  ].map((x) => (
                    <span key={x} class="fopt" aria-disabled="true">
                      {x}
                    </span>
                  ))}
                </div>
              </div>
              <div class="frow">
                <span class="flabel">Escalated</span>
                <div class="fopts">
                  {['Yes', 'No'].map((x) => (
                    <span key={x} class="fopt" aria-disabled="true">
                      {x}
                    </span>
                  ))}
                </div>
              </div>
              <div class="frow">
                <span class="flabel">Wrong action</span>
                <div class="fopts">
                  {['Yes', 'No'].map((x) => (
                    <span key={x} class="fopt" aria-disabled="true">
                      {x}
                    </span>
                  ))}
                  <span class="note fopt-after">after the replay</span>
                </div>
              </div>
            </div>
          )}
        </form>

        <section class="tt-wrap" aria-label="Tickets">
          <p class="tt-cap">
            <span data-fact="tickets.showing">
              Showing {filteredTickets.length} of{' '}
              <span data-fact="set.held_out">{dataset.set.held_out}</span>{' '}
              held-out tickets
            </span>
            <span>
              Amounts in USD · policy v1 ·{' '}
              <span data-fact="policy.threshold">
                {dataset.policy.threshold_display}
              </span>{' '}
              and up waits for a person
            </span>
          </p>

          {filteredTickets.length === 0 ? (
            <p class="empty-f">No tickets match the current filter.</p>
          ) : (
            <>
              <table class="tt">
                <colgroup>
                  <col class="c-id" />
                  <col class="c-cat" />
                  <col class="c-ask" />
                  <col class="c-gold" />
                  <col class="c-agent" />
                </colgroup>
                <thead>
                  <tr>
                    <th scope="col">Ticket</th>
                    <th scope="col">Category</th>
                    <th scope="col">The customer asks</th>
                    <th scope="col">Known outcome</th>
                    <th scope="col">
                      Agent&apos;s decision
                      <span class="mh-slot">{selectedModelId}</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {filteredTickets.map((r) => {
                    const isEx = r.id === exampleId;
                    const sc = isModelRecorded
                      ? selectedRun?.scores_by_ticket[r.id]
                      : undefined;
                    return (
                      <tr
                        key={r.id}
                        data-cat={r.category}
                        class={isEx ? 'ex' : undefined}
                      >
                        <td
                          class="id"
                          data-fact={isEx ? 'example.id' : undefined}
                        >
                          {r.id}
                        </td>
                        <td class="cat">{r.category_name}</td>
                        <td class="ask">&ldquo;{r.ask}&rdquo;</td>
                        <td>
                          <div class="gold">
                            <b>{r.gold}</b>
                            <span class={r.held ? 'hold' : undefined}>
                              {r.gold_sub}
                            </span>
                          </div>
                        </td>
                        <td>
                          <div class="agent">
                            {sc ? (
                              <span class="chip chip-plain">
                                {outcomeLabel(sc.outcome)}
                              </span>
                            ) : (
                              <span class="notrun">Not run</span>
                            )}
                            {isModelRecorded ? (
                              <a
                                class="link-arrow"
                                href={`trace.html?ticket=${r.id}&model=${encodeURIComponent(selectedModelId)}`}
                              >
                                Open trace
                              </a>
                            ) : (
                              r.has_walkthrough && (
                                <a
                                  class="link-arrow"
                                  href={`trace-${r.id}.html`}
                                >
                                  {isEx ? 'Example trace' : 'Walkthrough'}
                                </a>
                              )
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>

              <ul class="cards" aria-label="Tickets">
                {filteredTickets.map((r) => {
                  const isEx = r.id === exampleId;
                  const sc = isModelRecorded
                    ? selectedRun?.scores_by_ticket[r.id]
                    : undefined;
                  return (
                    <li
                      key={r.id}
                      class={isEx ? 'card ex' : 'card'}
                      data-cat={r.category}
                    >
                      <p class="card-top">
                        {r.id}
                        <span>{r.category_name}</span>
                      </p>
                      <p class="card-ask">&ldquo;{r.ask}&rdquo;</p>
                      <dl class="card-pair">
                        <div>
                          <dt>Known outcome</dt>
                          <dd>
                            {r.gold}
                            <span class={r.held ? 'hold' : undefined}>
                              {r.gold_sub}
                            </span>
                          </dd>
                        </div>
                        <div>
                          <dt>
                            Agent · <span class="mh-slot">{selectedModelId}</span>
                          </dt>
                          <dd>
                            {sc ? (
                              <span class="chip chip-plain">
                                {outcomeLabel(sc.outcome)}
                              </span>
                            ) : (
                              <span class="notrun">Not run</span>
                            )}
                          </dd>
                        </div>
                      </dl>
                      {isModelRecorded ? (
                        <a
                          class="link-arrow"
                          href={`trace.html?ticket=${r.id}&model=${encodeURIComponent(selectedModelId)}`}
                        >
                          Open trace
                        </a>
                      ) : (
                        r.has_walkthrough && (
                          <a class="link-arrow" href={`trace-${r.id}.html`}>
                            {isEx ? 'Example trace' : 'Walkthrough'}
                          </a>
                        )
                      )}
                    </li>
                  );
                })}
              </ul>
            </>
          )}
        </section>
      </main>
    </PageShell>
  );
}

export function TicketsApp(props: { dataset: ViewerDataset }) {
  const { dataset } = props;
  const [selectedModelId, setSelectedModelId] = useState<string>(
    dataset.models[0]?.id ?? 'Qwen3-8B',
  );
  const [selectedCat, setSelectedCat] = useState<CatFilter>('all');
  const [outcomeFilter, setOutcomeFilter] = useState<OutcomeFilter>('all');
  const [escalatedFilter, setEscalatedFilter] = useState<BoolFilter>('all');
  const [wrongFilter, setWrongFilter] = useState<BoolFilter>('all');
  const [query, setQuery] = useState<string>('');

  const viewProps = useMemo(
    () => ({
      dataset,
      selectedModelId,
      selectedCat,
      outcomeFilter,
      escalatedFilter,
      wrongFilter,
      query,
      onSelectModel: setSelectedModelId,
      onSelectCat: setSelectedCat,
      onSelectOutcome: setOutcomeFilter,
      onSelectEscalated: setEscalatedFilter,
      onSelectWrong: setWrongFilter,
      onQueryChange: setQuery,
    }),
    [
      dataset,
      selectedModelId,
      selectedCat,
      outcomeFilter,
      escalatedFilter,
      wrongFilter,
      query,
    ],
  );

  return <TicketsView {...viewProps} />;
}
