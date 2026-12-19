import './styles/viewer.css';
import { hydrate, render } from 'preact';
import { prependLoadAlert } from './format.ts';
import { loadViewerDataset } from './load-dataset.ts';
import { ReportApp } from './pages/ReportApp.tsx';

const root = document.getElementById('app');
if (root) {
  loadViewerDataset()
    .then((dataset) => {
      const mount = root.firstElementChild ? hydrate : render;
      mount(<ReportApp dataset={dataset} />, root);
    })
    .catch((err: unknown) => {
      prependLoadAlert(
        root,
        `Interactive bundle check failed (${String(err)}). Showing static prerendered report.`,
      );
    });
}
