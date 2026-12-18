// The "Demo · fictional client" plate. Its styling (css/plate.css) applies to the kit's <field-demo-label> element and to
// this plain-markup fallback alike; the element's own logic (which labels, which role) stays in the element.
import { escapeHTML } from "./html.js";
/** The plate's text, exactly: the label on every page that shows a fictional client. */
export const PLATE_TEXT = 'Demo · fictional client';
/** Everything css/plate.css styles as the plate. */
export const PLATE_SELECTOR = 'field-demo-label, .fk-plate';
/** The plate as plain markup, for pages that render without script. */
export function plateHTML(opts = {}) {
    const tag = opts.tag ?? 'p';
    const text = [PLATE_TEXT, ...(opts.extra ?? [])].join(' · ');
    const cls = opts.className ? ` ${escapeHTML(opts.className)}` : '';
    return `<${tag} class="fk-plate${cls}" role="note">${escapeHTML(text)}</${tag}>`;
}
