export interface HubLink {
    href: string;
    label: string;
    /** Words shown before the label on wider screens only, such as "All " in "All 12 projects". */
    widePrefix?: string;
    /** Marks the link to the page being shown. */
    current?: boolean;
}
export interface HubBarOptions {
    /** Where the field mark leads: the hub. */
    homeHref: string;
    /** The home link's accessible name. */
    homeLabel: string;
    /** Where you are, outermost first. Shown on wider screens. */
    crumbs?: readonly string[];
    /** Portfolio links. */
    links?: readonly HubLink[];
    /** The links' landmark name. */
    linksLabel?: string;
    /** Markup for the plate slot; the plain "Demo · fictional client" plate by default. */
    plate?: string;
}
export declare function hubBarHTML(opts: HubBarOptions): string;
