import './styles/viewer.css';
import { hydrate, render } from 'preact';
import { loadViewerDataset } from './load-dataset.ts';
import { TraceApp } from './pages/TraceApp.tsx';

const root = document.getElementById('app');
if (root) {
  loadViewerDataset()
    .then((dataset) => {
      const mount = root.firstElementChild ? hydrate : render;
      mount(<TraceApp dataset={dataset} />, root);
    })
    .catch((err: unknown) => {
      root.textContent = `Unable to load replay trace viewer: ${String(err)}`;
    });
}
