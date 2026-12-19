import type { PairKind } from './tokens.ts';
/** The least ratio each kind of pairing must reach. Logo pairs carry no text and fall under the logotype exception. */
export declare const MIN_RATIO: Readonly<Record<PairKind, number>>;
export declare function luminance(hex: string): number;
/** Contrast ratio between two colours, from 1 to 21. */
export declare function contrastRatio(a: string, b: string): number;
export declare function meetsMinimum(kind: PairKind, ratio: number): boolean;
/** The WCAG 2.x level a ratio reaches, for display on a brand board. */
export declare function wcagGrade(ratio: number): 'AAA' | 'AA' | 'AA large / UI' | 'below AA';
