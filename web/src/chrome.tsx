import {
  clientLogoSVG,
  fieldLogoSVG,
  hubBarHTML,
  plateHTML,
} from '@field-kit/design';
import type { ComponentChildren } from 'preact';

export type NavTab = 'report' | 'tickets' | 'method';

const HUB_INK = '#ecece7';
const CK_PAPER = '#eef0e9';

const PLATE_MARKUP = plateHTML({ extra: ['Synthetic data'] });
const FIELD_FOOTER_LOGO = fieldLogoSVG({ height: 22, ink: HUB_INK });
const CK_NAV_LOGO = clientLogoSVG('a', {
  height: 19,
  ink: CK_PAPER,
  colors: { paper: CK_PAPER, ink: CK_PAPER },
});

function buildHubBar(crumbLeaf: string): string {
  return hubBarHTML({
    homeHref: '/',
    homeLabel: 'field: all 12 projects',
    crumbs: [
      'Engagement A · Cotter & Key',
      `Project 10 · Shadow replay · ${crumbLeaf}`,
    ],
    linksLabel: 'Portfolio',
    links: [{ href: '/', widePrefix: 'All ', label: '12 projects' }],
  });
}

export function PageShell(props: {
  crumbLeaf: string;
  activeTab: NavTab;
  recordedRunsPresent: boolean;
  browserVerified?: boolean;
  children: ComponentChildren;
}) {
  const {
    crumbLeaf,
    activeTab,
    recordedRunsPresent,
    browserVerified = true,
    children,
  } = props;
  const hubMarkup = buildHubBar(crumbLeaf);

  return (
    <>
      <a class="fk-skip" href="#main">
        Skip to content
      </a>
      <div dangerouslySetInnerHTML={{ __html: hubMarkup }} />
      <nav class="ck-bar fk-on-dark" aria-label="Cotter & Key engagement">
        <a
          class="ck-home"
          href="report.html"
          aria-label="Cotter & Key: replay report"
        >
          <span
            class="ck-logo"
            role="img"
            aria-label="Cotter & Key"
            dangerouslySetInnerHTML={{ __html: CK_NAV_LOGO }}
          />
        </a>
        <div class="ck-tabs">
          <a
            class="ck-tab"
            href="report.html"
            aria-current={activeTab === 'report' ? 'page' : undefined}
          >
            Report
          </a>
          <a
            class="ck-tab"
            href="tickets.html"
            aria-current={activeTab === 'tickets' ? 'page' : undefined}
          >
            Tickets
          </a>
          <a
            class="ck-tab"
            href="method.html"
            aria-current={activeTab === 'method' ? 'page' : undefined}
          >
            Method
          </a>
        </div>
        <p class="ck-bar-note">
          <span class="ck-bar-dot" aria-hidden="true" />
          Support desk · replay before launch
        </p>
      </nav>

      {!browserVerified && (
        <div class="unverified-note" role="status" data-fact="subtle.missing">
          WebCrypto SHA-256 check not available in this browser context ·
          displaying build-checked bundle content.
        </div>
      )}

      {children}

      <footer class="hub-foot fk-on-dark">
        <div class="hub-foot-mark">
          <span
            role="img"
            aria-label="field"
            dangerouslySetInnerHTML={{ __html: FIELD_FOOTER_LOGO }}
          />
          <p class="hub-foot-line">
            Field deployment portfolio. Five fictional clients, twelve projects.
          </p>
        </div>
        <div class="hub-foot-fine">
          <div dangerouslySetInnerHTML={{ __html: PLATE_MARKUP }} />
          <p>
            Cotter &amp; Key is a fictional client. Every ticket, account, order
            and amount here is synthetic.{' '}
            {recordedRunsPresent
              ? 'All numbers come from content-addressed replay bundles.'
              : 'The replay has not run yet: no model output appears on these pages, and every result reads “to be measured”.'}
          </p>
        </div>
        <nav class="hub-foot-nav" aria-label="Project 10">
          <a href="report.html">Replay report</a>
          <a href="tickets.html">Tickets</a>
          <a href="method.html">Method</a>
        </nav>
      </footer>
    </>
  );
}

export function PlannedSlot(props: { text?: string }) {
  return (
    <span class="tbm" data-tbm="">
      {props.text ?? 'to be measured'}
    </span>
  );
}

export function ModelNameLabel(props: { name: string; index: number }) {
  const parts = props.name.split('Nemo-');
  return (
    <span data-fact={`model.${props.index}`}>
      {parts.length === 2 ? (
        <>
          {parts[0]}Nemo-
          <wbr />
          {parts[1]}
        </>
      ) : (
        props.name
      )}
    </span>
  );
}
