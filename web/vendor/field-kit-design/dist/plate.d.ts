/** The plate's text, exactly: the label on every page that shows a fictional client. */
export declare const PLATE_TEXT = "Demo \u00B7 fictional client";
/** Everything css/plate.css styles as the plate. */
export declare const PLATE_SELECTOR = "field-demo-label, .fk-plate";
export interface PlateOptions {
    /** Further labels, joined with " · " after the plate text, as the element joins its labels. */
    extra?: readonly string[];
    /** The element to use; `p` by default, `span` inside phrasing content. */
    tag?: 'p' | 'span' | 'div';
    className?: string;
}
/** The plate as plain markup, for pages that render without script. */
export declare function plateHTML(opts?: PlateOptions): string;
