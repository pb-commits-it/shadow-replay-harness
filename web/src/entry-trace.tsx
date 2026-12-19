import './styles/viewer.css';
import { hydrate, render } from 'preact';
import { prependLoadAlert } from './format.ts';
import { loadViewerDataset } from './load-dataset.ts';
import { TraceApp } from './pages/TraceApp.tsx';

const root = document.getElementById('app');
if (root) {
  loadViewerDataset()
    .then((dataset) => {
      const prerenderedTicket = root.getAttribute('data-prerendered-ticket');
      const params = new URLSearchParams(window.location.search);
      const queryTicket = params.get('ticket');
      const targetTicket =
        queryTicket && dataset.walkthrough.traces[queryTicket]
          ? queryTicket
          : prerenderedTicket && dataset.walkthrough.traces[prerenderedTicket]
            ? prerenderedTicket
            : dataset.walkthrough.default_ticket_id;

      if (root.firstElementChild && prerenderedTicket === targetTicket) {
        hydrate(
          <TraceApp dataset={dataset} initialTicketId={targetTicket} />,
          root,
        );
      } else {
        root.replaceChildren();
        render(
          <TraceApp dataset={dataset} initialTicketId={targetTicket} />,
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
