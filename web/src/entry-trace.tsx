import './styles/viewer.css';
import { hydrate, render } from 'preact';
import { resolveTraceTarget } from './assemble-dataset.ts';
import { prependLoadAlert } from './format.ts';
import { loadViewerDataset } from './load-dataset.ts';
import { TraceApp } from './pages/TraceApp.tsx';

const root = document.getElementById('app');
if (root) {
  loadViewerDataset()
    .then((dataset) => {
      const prerenderedTicket = root.getAttribute('data-prerendered-ticket');
      const prerenderedModel = root.getAttribute('data-prerendered-model');
      const params = new URLSearchParams(window.location.search);
      const queryTicket = params.get('ticket');
      const queryModel = params.get('model');

      const resolved = resolveTraceTarget(
        dataset,
        queryTicket ?? prerenderedTicket,
        queryModel ?? prerenderedModel,
      );

      if (
        root.firstElementChild &&
        prerenderedTicket === resolved.ticketId &&
        (!prerenderedModel || prerenderedModel === resolved.sourceKey) &&
        !queryModel
      ) {
        hydrate(
          <TraceApp
            dataset={dataset}
            initialTicketId={resolved.ticketId}
            initialSourceKey={resolved.sourceKey}
          />,
          root,
        );
      } else {
        root.replaceChildren();
        render(
          <TraceApp
            dataset={dataset}
            initialTicketId={resolved.ticketId}
            initialSourceKey={resolved.sourceKey}
          />,
          root,
        );
      }
    })
    .catch((err: unknown) => {
      prependLoadAlert(
        root,
        `Interactive bundle check failed (${String(err)}). Showing static prerendered trace.`,
      );
    });
}
