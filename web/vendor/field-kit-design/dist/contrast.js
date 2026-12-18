/** The least ratio each kind of pairing must reach. Logo pairs carry no text and fall under the logotype exception. */
export const MIN_RATIO = {
    text: 4.5, // 1.4.3, body text
    large: 3, // 1.4.3, large text only (24px, or 18.66px bold)
    graphic: 3, // 1.4.11, graphics and interface parts such as focus rings
    logo: 0, // 1.4.3 and 1.4.11 exempt logotypes; such a pair must never carry text
};
const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;
function channel(v) {
    const c = v / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}
export function luminance(hex) {
    if (!HEX.test(hex))
        throw new Error(`not a #rgb or #rrggbb colour: ${hex}`);
    const h = hex.slice(1);
    const n = parseInt(h.length === 3 ? h.replace(/./g, '$&$&') : h, 16);
    return 0.2126 * channel((n >> 16) & 255) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255);
}
/** Contrast ratio between two colours, from 1 to 21. */
export function contrastRatio(a, b) {
    const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
}
export function meetsMinimum(kind, ratio) {
    return ratio >= MIN_RATIO[kind];
}
/** The WCAG 2.x level a ratio reaches, for display on a brand board. */
export function wcagGrade(ratio) {
    return ratio >= 7 ? 'AAA' : ratio >= 4.5 ? 'AA' : ratio >= 3 ? 'AA large / UI' : 'below AA';
}
