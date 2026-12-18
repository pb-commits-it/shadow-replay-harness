# @field-kit/design

The shared look of the field deployment portfolio: colours, type, the `field` hub bar, the vernier mark and the "Demo · fictional client" plate. Every client in it is fictional.

It is plain CSS, SVG and small typed TypeScript functions that return markup, so any page can use it: a static site renders the markup at build time, and a Preact or other framework view can insert the same markup or use the same classes. Why it is built this way, and what came from the chosen design direction, is in [ADR 101](../../docs/adr/101-design-system.md).

## What's inside

| Path | What it is |
|---|---|
| `tokens/tokens.json` | The one source for every token: palettes (the hub, client A in full, clients B to E lighter), the declared colour pairings, type, spacing, layout and the focus ring. |
| `css/tokens.css`, `src/tokens.ts` | The same tokens as CSS custom properties (`--fk-…`) and as typed constants, both written from the JSON by `npm run tokens`. |
| `css/fonts.css`, `fonts/` | Five self-hosted, subset OFL faces with their licences and `fonts/SOURCES.json`. |
| `css/base.css` | Focus ring, screen-reader text and the skip link. |
| `css/plate.css`, `src/plate.ts` | The plate, for the kit's `<field-demo-label>` element and its plain-markup fallback. |
| `css/hub-bar.css`, `src/hub-bar.ts` | The hub bar: the field mark, a crumbs slot, the plate and a links slot. |
| `src/marks.ts`, `svg/` | The vernier mark, wordmarks, client marks and lockups, as SVG strings and as standalone files. |
| `src/contrast.ts` | WCAG 2.x contrast ratio, for brand boards and tests. |

## Use it

```sh
npm ci            # installs the pinned tools and compiles dist/ (the prepare script)
```

Import `css/index.css` for everything in order, or concatenate `tokens.css`, `fonts.css`, `base.css`, `plate.css` and `hub-bar.css`. The font URLs in `fonts.css` are relative to `css/`; a build that inlines the CSS rewrites them to wherever it serves `fonts/`.

```ts
import { hubBarHTML, plateHTML, clientMarkSVG, color } from '@field-kit/design';

const bar = hubBarHTML({
  homeHref: '/',
  homeLabel: 'field: all 12 projects',
  crumbs: ['Field deployment portfolio', 'Projects'],
  links: [{ href: '/', label: '12 projects', widePrefix: 'All ', current: true }],
});
```

On a dark ground, add `fk-on-dark` to the container so the focus ring turns hold yellow.

## Change it

- **Tokens:** edit `tokens/tokens.json`, run `npm run tokens`, then `npm test`. A new colour pairing goes in `pairs` with its kind (`text`, `large`, `graphic` or `logo`); the contrast test holds it to that kind's minimum.
- **Marks:** edit `src/marks.ts`, then `npm run svg` to rewrite `svg/`.
- **Fonts:** after `npm ci`, run `uv run --no-project --python 3.12 --with fonttools==4.69.1 --with brotli==1.2.1 python tools/subset_fonts.py`. It rewrites `fonts/` and `fonts/SOURCES.json`; two runs give the same bytes.

## Check it

```sh
npm run check     # typecheck, then every test
```

The tests check that the CSS and TypeScript tokens match the JSON, that every declared pairing meets WCAG AA for its kind, that every SVG parses and is vector only, that the plate text is exactly "Demo · fictional client", and that the fonts match their records and fit a byte budget (72 KiB in all, 36 KiB for the hub's first view; the reasoning is in ADR 101). One test checks the kit's `<field-demo-label>` element and is skipped by name until that module is on the same branch; set `FIELD_KIT_DEMO_LABEL` to its path to run it sooner.

## Licence

The package's code is MIT, like the rest of field-kit. The five fonts keep their own licence, the SIL Open Font License 1.1. The licence texts are in `fonts/licenses/`, and the upstream sources and versions are in `fonts/SOURCES.json`.
