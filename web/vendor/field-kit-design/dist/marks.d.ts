import { type WordmarkKey } from './wordmarks.ts';
export type ClientKey = 'a' | 'b' | 'c' | 'd' | 'e';
export declare const CLIENT_KEYS: readonly ClientKey[];
export interface SvgOptions {
    /** Accessible name. With one, the SVG is role="img"; without, it is hidden from assistive technology. */
    title?: string;
    className?: string;
}
/**
 * A main scale over a vernier scale. Main ticks every 4 units, vernier ticks every 3.6; they meet once, at 18, and
 * that aligned pair is the one red line.
 */
export declare const FIELD_MARK: {
    readonly size: 32;
    readonly main: readonly [2, 6, 10, 14, 22, 26, 30];
    readonly vernier: readonly [3.6, 7.2, 10.8, 14.4, 21.6, 25.2, 28.8];
    readonly aligned: 18;
};
export declare function fieldMarkSVG(opts?: SvgOptions & {
    size?: number;
    ink?: string;
    signal?: string;
}): string;
/** The favicon: the mark on an ink tile, drawn heavier so it holds at 16 px. */
export declare function fieldFaviconSVG(): string;
/** A wordmark; `height` is its cap height in px. */
export declare function wordmarkSVG(key: WordmarkKey, opts?: SvgOptions & {
    height?: number;
    fill?: string;
}): string;
/** Each client mark's colours. Defaults come from the tokens. */
export declare const MARK_COLORS: {
    readonly a: {
        readonly green: "#1e4a3a";
        readonly key: "#f2c12e";
        readonly paper: "#eef0e9";
        readonly ink: "#151a18";
    };
    readonly b: {
        readonly ink: "#1f3354";
        readonly accent: "#b8402f";
    };
    readonly c: {
        readonly ink: "#262626";
        readonly accent: "#e46a1b";
    };
    readonly d: {
        readonly ink: "#0f5257";
        readonly accent: "#b8893b";
    };
    readonly e: {
        readonly ink: "#1f4fbf";
        readonly accent: "#d2463a";
    };
};
export type MarkColors<C extends ClientKey> = {
    [K in keyof (typeof MARK_COLORS)[C]]?: string;
};
export declare function clientMarkSVG<C extends ClientKey>(client: C, opts?: SvgOptions & {
    size?: number;
    colors?: MarkColors<C>;
}): string;
/** The field mark and wordmark as one SVG; `height` is the wordmark's cap height in px. */
export declare function fieldLogoSVG(opts?: SvgOptions & {
    height?: number;
    ink?: string;
    signal?: string;
}): string;
/**
 * A client's mark beside its wordmark. `height` is the wordmark's cap height in px; `tag` adds the tag line where the
 * client has one (A, B and D). `ink` colours the words; `colors` the mark.
 */
export declare function clientLogoSVG<C extends ClientKey>(client: C, opts?: SvgOptions & {
    height?: number;
    tag?: boolean;
    ink?: string;
    colors?: MarkColors<C>;
}): string;
