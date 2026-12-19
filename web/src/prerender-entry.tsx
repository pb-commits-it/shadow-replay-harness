import { Fragment, type VNode } from 'preact';
export { resolveTraceTarget } from './assemble-dataset.ts';
export { fetchAndVerifyViewerDataset } from './load-dataset.ts';
import { resolveTraceTarget } from './assemble-dataset.ts';
import { MethodView } from './pages/MethodApp.tsx';
import { ReportView } from './pages/ReportApp.tsx';
import { TicketsView } from './pages/TicketsApp.tsx';
import { buildSteps, TraceView } from './pages/TraceApp.tsx';
import type { ViewerDataset } from './types.ts';

const VOID_ELEMENTS = new Set([
  'area',
  'base',
  'br',
  'col',
  'embed',
  'hr',
  'img',
  'input',
  'link',
  'meta',
  'param',
  'source',
  'track',
  'wbr',
]);

const BOOLEAN_ATTRS = new Set([
  'checked',
  'disabled',
  'hidden',
  'multiple',
  'open',
  'readonly',
  'required',
  'selected',
]);

export function escapeHtml(raw: string): string {
  return raw
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

function camelToKebab(name: string): string {
  return name.replace(/[A-Z]/g, (ch) => `-${ch.toLowerCase()}`);
}

function styleObjectToCss(styleObj: Record<string, unknown>): string {
  const parts: string[] = [];
  for (const [k, v] of Object.entries(styleObj)) {
    if (v === null || v === undefined || v === false || v === '') continue;
    const prop = k.startsWith('--') ? k : camelToKebab(k);
    parts.push(`${prop}:${String(v)}`);
  }
  return parts.join(';');
}

function isVNode(node: unknown): node is VNode<Record<string, unknown>> {
  return (
    typeof node === 'object' &&
    node !== null &&
    'type' in node &&
    'props' in node
  );
}

export function renderNode(node: unknown): string {
  if (node === null || node === undefined || typeof node === 'boolean') {
    return '';
  }
  if (typeof node === 'string' || typeof node === 'number') {
    return escapeHtml(String(node));
  }
  if (Array.isArray(node)) {
    return node.map(renderNode).join('');
  }
  if (!isVNode(node)) {
    return escapeHtml(String(node));
  }

  const { type, props } = node;
  if (type === Fragment) {
    return renderNode(props.children);
  }

  if (typeof type === 'function') {
    const fn = type as (p: Record<string, unknown>) => unknown;
    return renderNode(fn(props));
  }

  if (typeof type !== 'string') {
    return '';
  }

  let attrs = '';
  let innerHtml: string | null = null;

  for (const [rawKey, val] of Object.entries(props)) {
    if (
      rawKey === 'children' ||
      rawKey === 'key' ||
      rawKey === 'ref' ||
      typeof val === 'function' ||
      val === null ||
      val === undefined
    ) {
      continue;
    }
    if (rawKey === 'dangerouslySetInnerHTML') {
      const htmlHolder = val as { __html?: string };
      innerHtml = String(htmlHolder.__html ?? '');
      continue;
    }

    const attrName =
      rawKey === 'className'
        ? 'class'
        : rawKey === 'htmlFor'
          ? 'for'
          : rawKey;

    if (attrName === 'style' && typeof val === 'object') {
      const css = styleObjectToCss(val as Record<string, unknown>);
      if (css) attrs += ` style="${escapeHtml(css)}"`;
      continue;
    }

    if (BOOLEAN_ATTRS.has(attrName)) {
      if (val) attrs += ` ${attrName}`;
      continue;
    }

    if (typeof val === 'boolean') {
      if (attrName.startsWith('aria-') || attrName.startsWith('data-')) {
        attrs += ` ${attrName}="${String(val)}"`;
      } else if (val) {
        attrs += ` ${attrName}`;
      }
      continue;
    }

    attrs += ` ${attrName}="${escapeHtml(String(val))}"`;
  }

  if (VOID_ELEMENTS.has(type)) {
    return `<${type}${attrs}>`;
  }

  const body = innerHtml !== null ? innerHtml : renderNode(props.children);
  return `<${type}${attrs}>${body}</${type}>`;
}

export interface PrerenderedScreen {
  templateFile: string;
  markup: string;
  prerenderedTicketId?: string;
  prerenderedModel?: string;
}

export function renderScreens(
  dataset: ViewerDataset,
): Record<string, PrerenderedScreen> {
  const defaultModel = dataset.models[0]?.id ?? 'Qwen3-8B';
  const defaultTicketId = dataset.walkthrough.default_ticket_id;
  const defaultTraceSource = dataset.recorded_runs_present
    ? defaultModel
    : 'walkthrough';

  const reportMarkup = renderNode(
    <ReportView dataset={dataset} wallModelId={defaultModel} />,
  );
  const ticketsMarkup = renderNode(
    <TicketsView
      dataset={dataset}
      selectedModelId={defaultModel}
      selectedCat="all"
      outcomeFilter="all"
      escalatedFilter="all"
      wrongFilter="all"
      query=""
    />,
  );
  const methodMarkup = renderNode(<MethodView dataset={dataset} />);

  function renderTraceForTicket(tid: string, sourceKey: string): string {
    const resolved = resolveTraceTarget(dataset, tid, sourceKey);
    const stepCount = buildSteps(
      resolved.detail,
      dataset.policy.threshold_display,
      resolved.isExample,
    ).length;
    return renderNode(
      <TraceView
        dataset={dataset}
        ticketId={resolved.ticketId}
        sourceKey={resolved.sourceKey}
        currentStep={stepCount}
        playing={false}
        checkedBodies={[]}
        checkingBodies={false}
        rawError={null}
      />,
    );
  }

  const screens: Record<string, PrerenderedScreen> = {
    'index.html': {
      templateFile: 'index.html',
      markup: reportMarkup,
    },
    'report.html': {
      templateFile: 'report.html',
      markup: reportMarkup,
    },
    'tickets.html': {
      templateFile: 'tickets.html',
      markup: ticketsMarkup,
    },
    'trace.html': {
      templateFile: 'trace.html',
      markup: renderTraceForTicket(defaultTicketId, defaultTraceSource),
      prerenderedTicketId: defaultTicketId,
      prerenderedModel: defaultTraceSource,
    },
    'method.html': {
      templateFile: 'method.html',
      markup: methodMarkup,
    },
  };

  for (const tid of dataset.walkthrough.featured_ticket_ids) {
    screens[`trace-${tid}.html`] = {
      templateFile: 'trace.html',
      markup: renderTraceForTicket(tid, defaultTraceSource),
      prerenderedTicketId: tid,
      prerenderedModel: defaultTraceSource,
    };
  }

  return screens;
}

export function injectPrerenderedMarkup(params: {
  templateHtml: string;
  markup: string;
  pins: {
    bundlesIndexSha256: string;
    comparisonSha256: string;
    datasetManifestSha256: string;
  };
  prerenderedTicketId?: string;
  prerenderedModel?: string;
}): string {
  const { templateHtml, markup, pins, prerenderedTicketId, prerenderedModel } =
    params;
  if (!templateHtml.includes('<div id="app"></div>')) {
    throw new Error('Expected empty <div id="app"></div> in HTML template');
  }
  if (!templateHtml.includes('</head>')) {
    throw new Error('Expected </head> in HTML template');
  }

  const metaTags = [
    `<meta name="srh-bundles-index-sha256" content="${escapeHtml(pins.bundlesIndexSha256)}" />`,
    `<meta name="srh-comparison-sha256" content="${escapeHtml(pins.comparisonSha256)}" />`,
    `<meta name="srh-tickets-manifest-sha256" content="${escapeHtml(pins.datasetManifestSha256)}" />`,
  ].join('\n    ');

  const ticketAttr = prerenderedTicketId
    ? ` data-prerendered-ticket="${escapeHtml(prerenderedTicketId)}"`
    : '';
  const modelAttr = prerenderedModel
    ? ` data-prerendered-model="${escapeHtml(prerenderedModel)}"`
    : '';

  // Function replacers prevent $-pattern ($`, $', $&, $$) expansion on untrusted markup!
  const withHead = templateHtml.replace(
    '</head>',
    () => `    ${metaTags}\n  </head>`,
  );
  return withHead.replace(
    '<div id="app"></div>',
    () => `<div id="app"${ticketAttr}${modelAttr}>${markup}</div>`,
  );
}
