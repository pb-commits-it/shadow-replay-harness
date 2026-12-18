import { Fragment, options, type ComponentType, type VNode } from 'preact';
import { MethodApp } from './pages/MethodApp.tsx';
import { ReportApp } from './pages/ReportApp.tsx';
import { TicketsApp } from './pages/TicketsApp.tsx';
import { TraceApp } from './pages/TraceApp.tsx';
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

function escapeHtml(raw: string): string {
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

interface InternalHooksOption {
  __s?: boolean;
  __r?: (vnode: unknown) => void;
  diffed?: (vnode: unknown) => void;
}

function renderNode(node: unknown): string {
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
    const fn = type as ComponentType<Record<string, unknown>>;
    const instance: Record<string, unknown> = {
      props,
      context: {},
      __v: node,
      setState: () => undefined,
    };
    (node as unknown as Record<string, unknown>).__c = instance;
    const hookOpts = options as unknown as InternalHooksOption;
    const prevSkip = hookOpts.__s;
    hookOpts.__s = true;
    hookOpts.__r?.(node);
    const rendered =
      typeof fn.prototype?.render === 'function'
        ? new (fn as unknown as new (p: Record<string, unknown>) => {
            render: (p: Record<string, unknown>) => unknown;
          })(props).render(props)
        : (fn as (p: Record<string, unknown>) => unknown)(props);
    hookOpts.diffed?.(node);
    hookOpts.__s = prevSkip;
    return renderNode(rendered);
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

export function renderScreens(dataset: ViewerDataset): Record<string, string> {
  return {
    'report.html': renderNode(<ReportApp dataset={dataset} />),
    'tickets.html': renderNode(<TicketsApp dataset={dataset} />),
    'trace.html': renderNode(<TraceApp dataset={dataset} />),
    'method.html': renderNode(<MethodApp dataset={dataset} />),
  };
}
