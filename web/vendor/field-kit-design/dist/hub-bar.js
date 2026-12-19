// The `field` hub bar: the mark back to the hub, a crumbs slot saying where you are, the demo plate and a links slot.
// It sits above any client's own chrome on every page (the hub's identity). Markup only; css/hub-bar.css styles it.
import { escapeHTML } from "./html.js";
import { fieldLogoSVG } from "./marks.js";
import { plateHTML } from "./plate.js";
import { color } from "./tokens.js";
const attr = (name, value) => ` ${name}="${escapeHTML(value)}"`;
function link(l) {
    const prefix = l.widePrefix ? `<span class="fk-hub-wide">${escapeHTML(l.widePrefix)}</span>` : '';
    return `<a${attr('href', l.href)}${l.current ? ' aria-current="page"' : ''}>${prefix}${escapeHTML(l.label)}</a>`;
}
export function hubBarHTML(opts) {
    const crumbs = (opts.crumbs ?? [])
        .map((c) => `<span>${escapeHTML(c)}</span>`)
        .join('<span class="fk-hub-crumbs-sep" aria-hidden="true"></span>');
    const links = opts.links?.length
        ? `<nav class="fk-hub-links"${attr('aria-label', opts.linksLabel ?? 'Portfolio')}>${opts.links.map(link).join('')}</nav>`
        : '';
    return (`<header class="fk-hub-bar fk-on-dark">` +
        `<a class="fk-hub-home"${attr('href', opts.homeHref)}${attr('aria-label', opts.homeLabel)}>` +
        fieldLogoSVG({ height: 15, ink: color.hub['on-ink'], title: '' }) +
        `</a>` +
        (crumbs ? `<p class="fk-hub-crumbs">${crumbs}</p>` : '') +
        (opts.plate ?? plateHTML()) +
        links +
        `</header>`);
}
