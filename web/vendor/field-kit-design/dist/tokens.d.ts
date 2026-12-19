export type PairKind = 'text' | 'large' | 'graphic' | 'logo';
export interface TokenPair {
    readonly fg: string;
    readonly bg: string;
    readonly fgHex: string;
    readonly bgHex: string;
    readonly kind: PairKind;
    readonly use: string;
}
/** Every colour as a hex value, refs resolved. */
export declare const color: {
    readonly hub: {
        readonly ink: "#111315";
        readonly "ink-2": "#1b1e21";
        readonly paper: "#f3f3f0";
        readonly "paper-2": "#fbfbf9";
        readonly "text-2": "#33373c";
        readonly graphite: "#565b62";
        readonly rule: "#cfd0cb";
        readonly signal: "#e0401f";
        readonly "signal-text": "#b3301a";
        readonly "signal-text-on-ink": "#ff7a5c";
        readonly "on-ink": "#ecece7";
        readonly "on-ink-2": "#c9ccd0";
        readonly "on-ink-dim": "#a9adb2";
        readonly "on-ink-faint": "#6a7077";
    };
    readonly plate: {
        readonly "face-top": "#2a2e33";
        readonly "face-bottom": "#1d2024";
        readonly edge: "#555b62";
        readonly text: "#f1f1ec";
        readonly "screw-hi": "#9aa0a6";
        readonly "screw-lo": "#4b5056";
        readonly slot: "#23262a";
        readonly ring: "#111315";
    };
    readonly focus: {
        readonly "on-light": "#151a18";
        readonly "on-dark": "#f2c12e";
    };
    readonly a: {
        readonly ink: "#151a18";
        readonly paper: "#eef0e9";
        readonly "paper-2": "#f8f9f5";
        readonly steel: "#4a5550";
        readonly rule: "#c5ccc3";
        readonly green: "#1e4a3a";
        readonly "green-2": "#2f6450";
        readonly "green-ink": "#1b4334";
        readonly "on-green": "#d5ded8";
        readonly "on-green-dim": "#cbd6cf";
        readonly hold: "#f2c12e";
        readonly "hold-2": "#fbe9a8";
        readonly "hold-ink": "#5f4700";
        readonly stop: "#c92a1c";
        readonly "on-stop": "#ffffff";
        readonly "stop-ink": "#a12013";
        readonly greenbar: "#dde8db";
        readonly ok: "#2f9a5f";
    };
    readonly b: {
        readonly ink: "#1f3354";
        readonly mercury: "#c9d2dc";
        readonly accent: "#b8402f";
        readonly ground: "#f5f6f8";
    };
    readonly c: {
        readonly ink: "#262626";
        readonly accent: "#e46a1b";
        readonly sand: "#d9c9a3";
        readonly ground: "#f4f1ea";
    };
    readonly d: {
        readonly ink: "#0f5257";
        readonly accent: "#b8893b";
        readonly ground: "#e6e2d8";
    };
    readonly e: {
        readonly ink: "#1f4fbf";
        readonly accent: "#d2463a";
        readonly "accent-text": "#c13a2f";
        readonly ground: "#f4f6fa";
    };
};
/** Every colour with its role and custom property, for brand boards and docs. */
export declare const swatches: readonly [{
    readonly token: "hub.ink";
    readonly hex: "#111315";
    readonly cssVar: "--fk-hub-ink";
    readonly role: "Hub bar, footer, type on paper";
}, {
    readonly token: "hub.ink-2";
    readonly hex: "#1b1e21";
    readonly cssVar: "--fk-hub-ink-2";
    readonly role: "Raised surfaces on ink";
}, {
    readonly token: "hub.paper";
    readonly hex: "#f3f3f0";
    readonly cssVar: "--fk-hub-paper";
    readonly role: "Hub page ground";
}, {
    readonly token: "hub.paper-2";
    readonly hex: "#fbfbf9";
    readonly cssVar: "--fk-hub-paper-2";
    readonly role: "Raised surfaces on paper";
}, {
    readonly token: "hub.text-2";
    readonly hex: "#33373c";
    readonly cssVar: "--fk-hub-text-2";
    readonly role: "Lead and row text on paper";
}, {
    readonly token: "hub.graphite";
    readonly hex: "#565b62";
    readonly cssVar: "--fk-hub-graphite";
    readonly role: "Secondary type on paper";
}, {
    readonly token: "hub.rule";
    readonly hex: "#cfd0cb";
    readonly cssVar: "--fk-hub-rule";
    readonly role: "Rules and scale ticks on paper";
}, {
    readonly token: "hub.signal";
    readonly hex: "#e0401f";
    readonly cssVar: "--fk-hub-signal";
    readonly role: "The aligned line only; never text";
}, {
    readonly token: "hub.signal-text";
    readonly hex: "#b3301a";
    readonly cssVar: "--fk-hub-signal-text";
    readonly role: "Red text on paper";
}, {
    readonly token: "hub.signal-text-on-ink";
    readonly hex: "#ff7a5c";
    readonly cssVar: "--fk-hub-signal-text-on-ink";
    readonly role: "Red text on ink: the aligned reading only";
}, {
    readonly token: "hub.on-ink";
    readonly hex: "#ecece7";
    readonly cssVar: "--fk-hub-on-ink";
    readonly role: "Type on ink";
}, {
    readonly token: "hub.on-ink-2";
    readonly hex: "#c9ccd0";
    readonly cssVar: "--fk-hub-on-ink-2";
    readonly role: "Lead text on ink";
}, {
    readonly token: "hub.on-ink-dim";
    readonly hex: "#a9adb2";
    readonly cssVar: "--fk-hub-on-ink-dim";
    readonly role: "Secondary type on ink";
}, {
    readonly token: "hub.on-ink-faint";
    readonly hex: "#6a7077";
    readonly cssVar: "--fk-hub-on-ink-faint";
    readonly role: "Separators on ink; graphic only, never text";
}, {
    readonly token: "plate.face-top";
    readonly hex: "#2a2e33";
    readonly cssVar: "--fk-plate-face-top";
    readonly role: "Plate face, top of the gradient";
}, {
    readonly token: "plate.face-bottom";
    readonly hex: "#1d2024";
    readonly cssVar: "--fk-plate-face-bottom";
    readonly role: "Plate face, bottom of the gradient";
}, {
    readonly token: "plate.edge";
    readonly hex: "#555b62";
    readonly cssVar: "--fk-plate-edge";
    readonly role: "Plate border";
}, {
    readonly token: "plate.text";
    readonly hex: "#f1f1ec";
    readonly cssVar: "--fk-plate-text";
    readonly role: "Plate lettering";
}, {
    readonly token: "plate.screw-hi";
    readonly hex: "#9aa0a6";
    readonly cssVar: "--fk-plate-screw-hi";
    readonly role: "Screw head highlight";
}, {
    readonly token: "plate.screw-lo";
    readonly hex: "#4b5056";
    readonly cssVar: "--fk-plate-screw-lo";
    readonly role: "Screw head shade";
}, {
    readonly token: "plate.slot";
    readonly hex: "#23262a";
    readonly cssVar: "--fk-plate-slot";
    readonly role: "Screw slot";
}, {
    readonly token: "plate.ring";
    readonly hex: "#111315";
    readonly cssVar: "--fk-plate-ring";
    readonly role: "Ring around each screw";
}, {
    readonly token: "focus.on-light";
    readonly hex: "#151a18";
    readonly cssVar: "--fk-focus-on-light";
    readonly role: "Focus ring on light grounds";
}, {
    readonly token: "focus.on-dark";
    readonly hex: "#f2c12e";
    readonly cssVar: "--fk-focus-on-dark";
    readonly role: "Focus ring on dark grounds (hold yellow's one other use)";
}, {
    readonly token: "a.ink";
    readonly hex: "#151a18";
    readonly cssVar: "--fk-a-ink";
    readonly role: "Machine ink: type, engraving line";
}, {
    readonly token: "a.paper";
    readonly hex: "#eef0e9";
    readonly cssVar: "--fk-a-paper";
    readonly role: "Catalogue paper: ground";
}, {
    readonly token: "a.paper-2";
    readonly hex: "#f8f9f5";
    readonly cssVar: "--fk-a-paper-2";
    readonly role: "Raised surfaces";
}, {
    readonly token: "a.steel";
    readonly hex: "#4a5550";
    readonly cssVar: "--fk-a-steel";
    readonly role: "Secondary type";
}, {
    readonly token: "a.rule";
    readonly hex: "#c5ccc3";
    readonly cssVar: "--fk-a-rule";
    readonly role: "Rules";
}, {
    readonly token: "a.green";
    readonly hex: "#1e4a3a";
    readonly cssVar: "--fk-a-green";
    readonly role: "Drive green: logo, app bar, primary buttons";
}, {
    readonly token: "a.green-2";
    readonly hex: "#2f6450";
    readonly cssVar: "--fk-a-green-2";
    readonly role: "Drive green, hover";
}, {
    readonly token: "a.green-ink";
    readonly hex: "#1b4334";
    readonly cssVar: "--fk-a-green-ink";
    readonly role: "Ledger text on green-bar";
}, {
    readonly token: "a.on-green";
    readonly hex: "#d5ded8";
    readonly cssVar: "--fk-a-on-green";
    readonly role: "App bar tabs on drive green";
}, {
    readonly token: "a.on-green-dim";
    readonly hex: "#cbd6cf";
    readonly cssVar: "--fk-a-on-green-dim";
    readonly role: "Secondary type on drive green";
}, {
    readonly token: "a.hold";
    readonly hex: "#f2c12e";
    readonly cssVar: "--fk-a-hold";
    readonly role: "Hold yellow: waiting states, the logo key, focus rings on dark";
}, {
    readonly token: "a.hold-2";
    readonly hex: "#fbe9a8";
    readonly cssVar: "--fk-a-hold-2";
    readonly role: "Hold tag body";
}, {
    readonly token: "a.hold-ink";
    readonly hex: "#5f4700";
    readonly cssVar: "--fk-a-hold-ink";
    readonly role: "Text on the hold tag body";
}, {
    readonly token: "a.stop";
    readonly hex: "#c92a1c";
    readonly cssVar: "--fk-a-stop";
    readonly role: "Stop red: E-stop, kills, refusals";
}, {
    readonly token: "a.on-stop";
    readonly hex: "#ffffff";
    readonly cssVar: "--fk-a-on-stop";
    readonly role: "Label on stop red";
}, {
    readonly token: "a.stop-ink";
    readonly hex: "#a12013";
    readonly cssVar: "--fk-a-stop-ink";
    readonly role: "Refusal text";
}, {
    readonly token: "a.greenbar";
    readonly hex: "#dde8db";
    readonly cssVar: "--fk-a-greenbar";
    readonly role: "Green-bar: ledger rows";
}, {
    readonly token: "a.ok";
    readonly hex: "#2f9a5f";
    readonly cssVar: "--fk-a-ok";
    readonly role: "Run green: lamps only, never text";
}, {
    readonly token: "b.ink";
    readonly hex: "#1f3354";
    readonly cssVar: "--fk-b-ink";
    readonly role: "Navy: mark and type";
}, {
    readonly token: "b.mercury";
    readonly hex: "#c9d2dc";
    readonly cssVar: "--fk-b-mercury";
    readonly role: "Mercury: grounds and rules";
}, {
    readonly token: "b.accent";
    readonly hex: "#b8402f";
    readonly cssVar: "--fk-b-accent";
    readonly role: "Barometer red: the one accent";
}, {
    readonly token: "b.ground";
    readonly hex: "#f5f6f8";
    readonly cssVar: "--fk-b-ground";
    readonly role: "Page ground";
}, {
    readonly token: "c.ink";
    readonly hex: "#262626";
    readonly cssVar: "--fk-c-ink";
    readonly role: "Cast iron: mark and type";
}, {
    readonly token: "c.accent";
    readonly hex: "#e46a1b";
    readonly cssVar: "--fk-c-accent";
    readonly role: "Molten: the pour, the one accent";
}, {
    readonly token: "c.sand";
    readonly hex: "#d9c9a3";
    readonly cssVar: "--fk-c-sand";
    readonly role: "Foundry sand: grounds, sparingly";
}, {
    readonly token: "c.ground";
    readonly hex: "#f4f1ea";
    readonly cssVar: "--fk-c-ground";
    readonly role: "Page ground";
}, {
    readonly token: "d.ink";
    readonly hex: "#0f5257";
    readonly cssVar: "--fk-d-ink";
    readonly role: "Canal teal: mark and type";
}, {
    readonly token: "d.accent";
    readonly hex: "#b8893b";
    readonly cssVar: "--fk-d-accent";
    readonly role: "Brass: the mark only, never text";
}, {
    readonly token: "d.ground";
    readonly hex: "#e6e2d8";
    readonly cssVar: "--fk-d-ground";
    readonly role: "Towpath stone: ground";
}, {
    readonly token: "e.ink";
    readonly hex: "#1f4fbf";
    readonly cssVar: "--fk-e-ink";
    readonly role: "Blue pencil: mark and type";
}, {
    readonly token: "e.accent";
    readonly hex: "#d2463a";
    readonly cssVar: "--fk-e-accent";
    readonly role: "Red pencil: the line in the mark; graphic only";
}, {
    readonly token: "e.accent-text";
    readonly hex: "#c13a2f";
    readonly cssVar: "--fk-e-accent-text";
    readonly role: "Red pencil, darkened for text";
}, {
    readonly token: "e.ground";
    readonly hex: "#f4f6fa";
    readonly cssVar: "--fk-e-ground";
    readonly role: "Vellum: ground";
}];
/** Every colour pairing the tokens declare. The contrast test checks each against the minimum for its kind. */
export declare const pairs: readonly [{
    readonly fg: "hub.on-ink";
    readonly bg: "hub.ink";
    readonly fgHex: "#ecece7";
    readonly bgHex: "#111315";
    readonly kind: "text";
    readonly use: "Hub bar and footer text";
}, {
    readonly fg: "hub.on-ink-dim";
    readonly bg: "hub.ink";
    readonly fgHex: "#a9adb2";
    readonly bgHex: "#111315";
    readonly kind: "text";
    readonly use: "Hub bar crumbs and links";
}, {
    readonly fg: "hub.on-ink-2";
    readonly bg: "hub.ink";
    readonly fgHex: "#c9ccd0";
    readonly bgHex: "#111315";
    readonly kind: "text";
    readonly use: "Lead text on ink";
}, {
    readonly fg: "hub.signal-text-on-ink";
    readonly bg: "hub.ink";
    readonly fgHex: "#ff7a5c";
    readonly bgHex: "#111315";
    readonly kind: "text";
    readonly use: "The aligned reading on the scale";
}, {
    readonly fg: "hub.on-ink-faint";
    readonly bg: "hub.ink";
    readonly fgHex: "#6a7077";
    readonly bgHex: "#111315";
    readonly kind: "graphic";
    readonly use: "Crumb separators";
}, {
    readonly fg: "hub.signal";
    readonly bg: "hub.ink";
    readonly fgHex: "#e0401f";
    readonly bgHex: "#111315";
    readonly kind: "graphic";
    readonly use: "Aligned line on ink";
}, {
    readonly fg: "hub.ink";
    readonly bg: "hub.paper";
    readonly fgHex: "#111315";
    readonly bgHex: "#f3f3f0";
    readonly kind: "text";
    readonly use: "Hub page text";
}, {
    readonly fg: "hub.text-2";
    readonly bg: "hub.paper";
    readonly fgHex: "#33373c";
    readonly bgHex: "#f3f3f0";
    readonly kind: "text";
    readonly use: "Lead and row text";
}, {
    readonly fg: "hub.graphite";
    readonly bg: "hub.paper";
    readonly fgHex: "#565b62";
    readonly bgHex: "#f3f3f0";
    readonly kind: "text";
    readonly use: "Secondary text";
}, {
    readonly fg: "hub.signal-text";
    readonly bg: "hub.paper";
    readonly fgHex: "#b3301a";
    readonly bgHex: "#f3f3f0";
    readonly kind: "text";
    readonly use: "Red text on paper";
}, {
    readonly fg: "hub.signal";
    readonly bg: "hub.paper";
    readonly fgHex: "#e0401f";
    readonly bgHex: "#f3f3f0";
    readonly kind: "graphic";
    readonly use: "Aligned line on paper";
}, {
    readonly fg: "hub.graphite";
    readonly bg: "hub.paper";
    readonly fgHex: "#565b62";
    readonly bgHex: "#f3f3f0";
    readonly kind: "graphic";
    readonly use: "Outline of the fictional-client tag";
}, {
    readonly fg: "plate.text";
    readonly bg: "plate.face-top";
    readonly fgHex: "#f1f1ec";
    readonly bgHex: "#2a2e33";
    readonly kind: "text";
    readonly use: "Plate lettering, top of the face";
}, {
    readonly fg: "plate.text";
    readonly bg: "plate.face-bottom";
    readonly fgHex: "#f1f1ec";
    readonly bgHex: "#1d2024";
    readonly kind: "text";
    readonly use: "Plate lettering, bottom of the face";
}, {
    readonly fg: "focus.on-light";
    readonly bg: "hub.paper";
    readonly fgHex: "#151a18";
    readonly bgHex: "#f3f3f0";
    readonly kind: "graphic";
    readonly use: "Focus ring on hub paper";
}, {
    readonly fg: "focus.on-light";
    readonly bg: "a.paper";
    readonly fgHex: "#151a18";
    readonly bgHex: "#eef0e9";
    readonly kind: "graphic";
    readonly use: "Focus ring on catalogue paper";
}, {
    readonly fg: "focus.on-light";
    readonly bg: "b.ground";
    readonly fgHex: "#151a18";
    readonly bgHex: "#f5f6f8";
    readonly kind: "graphic";
    readonly use: "Focus ring on client B's ground";
}, {
    readonly fg: "focus.on-light";
    readonly bg: "c.ground";
    readonly fgHex: "#151a18";
    readonly bgHex: "#f4f1ea";
    readonly kind: "graphic";
    readonly use: "Focus ring on client C's ground";
}, {
    readonly fg: "focus.on-light";
    readonly bg: "d.ground";
    readonly fgHex: "#151a18";
    readonly bgHex: "#e6e2d8";
    readonly kind: "graphic";
    readonly use: "Focus ring on client D's ground";
}, {
    readonly fg: "focus.on-light";
    readonly bg: "e.ground";
    readonly fgHex: "#151a18";
    readonly bgHex: "#f4f6fa";
    readonly kind: "graphic";
    readonly use: "Focus ring on client E's ground";
}, {
    readonly fg: "focus.on-dark";
    readonly bg: "hub.ink";
    readonly fgHex: "#f2c12e";
    readonly bgHex: "#111315";
    readonly kind: "graphic";
    readonly use: "Focus ring on the hub bar and footer";
}, {
    readonly fg: "focus.on-dark";
    readonly bg: "a.green";
    readonly fgHex: "#f2c12e";
    readonly bgHex: "#1e4a3a";
    readonly kind: "graphic";
    readonly use: "Focus ring on the app bar";
}, {
    readonly fg: "focus.on-dark";
    readonly bg: "a.ink";
    readonly fgHex: "#f2c12e";
    readonly bgHex: "#151a18";
    readonly kind: "graphic";
    readonly use: "Focus ring on machine ink";
}, {
    readonly fg: "hub.ink";
    readonly bg: "a.paper";
    readonly fgHex: "#111315";
    readonly bgHex: "#eef0e9";
    readonly kind: "text";
    readonly use: "Hub text on client A's ground";
}, {
    readonly fg: "a.green";
    readonly bg: "a.paper";
    readonly fgHex: "#1e4a3a";
    readonly bgHex: "#eef0e9";
    readonly kind: "text";
    readonly use: "Drive green text on catalogue paper";
}, {
    readonly fg: "a.green";
    readonly bg: "hub.paper";
    readonly fgHex: "#1e4a3a";
    readonly bgHex: "#f3f3f0";
    readonly kind: "text";
    readonly use: "Client A's name on hub paper";
}, {
    readonly fg: "b.ink";
    readonly bg: "hub.paper";
    readonly fgHex: "#1f3354";
    readonly bgHex: "#f3f3f0";
    readonly kind: "text";
    readonly use: "Client B's name on hub paper";
}, {
    readonly fg: "c.ink";
    readonly bg: "hub.paper";
    readonly fgHex: "#262626";
    readonly bgHex: "#f3f3f0";
    readonly kind: "text";
    readonly use: "Client C's name on hub paper";
}, {
    readonly fg: "d.ink";
    readonly bg: "hub.paper";
    readonly fgHex: "#0f5257";
    readonly bgHex: "#f3f3f0";
    readonly kind: "text";
    readonly use: "Client D's name on hub paper";
}, {
    readonly fg: "e.ink";
    readonly bg: "hub.paper";
    readonly fgHex: "#1f4fbf";
    readonly bgHex: "#f3f3f0";
    readonly kind: "text";
    readonly use: "Client E's name on hub paper";
}, {
    readonly fg: "hub.ink";
    readonly bg: "hub.on-ink";
    readonly fgHex: "#111315";
    readonly bgHex: "#ecece7";
    readonly kind: "text";
    readonly use: "Label of a light button on ink";
}, {
    readonly fg: "hub.ink";
    readonly bg: "hub.paper-2";
    readonly fgHex: "#111315";
    readonly bgHex: "#fbfbf9";
    readonly kind: "text";
    readonly use: "Label of a light button on ink, hovered";
}, {
    readonly fg: "hub.text-2";
    readonly bg: "a.paper";
    readonly fgHex: "#33373c";
    readonly bgHex: "#eef0e9";
    readonly kind: "text";
    readonly use: "Row text on client A's ground";
}, {
    readonly fg: "hub.ink";
    readonly bg: "b.ground";
    readonly fgHex: "#111315";
    readonly bgHex: "#f5f6f8";
    readonly kind: "text";
    readonly use: "Hub text on client B's ground";
}, {
    readonly fg: "hub.ink";
    readonly bg: "c.ground";
    readonly fgHex: "#111315";
    readonly bgHex: "#f4f1ea";
    readonly kind: "text";
    readonly use: "Hub text on client C's ground";
}, {
    readonly fg: "hub.ink";
    readonly bg: "d.ground";
    readonly fgHex: "#111315";
    readonly bgHex: "#e6e2d8";
    readonly kind: "text";
    readonly use: "Hub text on client D's ground";
}, {
    readonly fg: "hub.ink";
    readonly bg: "e.ground";
    readonly fgHex: "#111315";
    readonly bgHex: "#f4f6fa";
    readonly kind: "text";
    readonly use: "Hub text on client E's ground";
}, {
    readonly fg: "hub.graphite";
    readonly bg: "a.paper";
    readonly fgHex: "#565b62";
    readonly bgHex: "#eef0e9";
    readonly kind: "text";
    readonly use: "Secondary text on client A's ground";
}, {
    readonly fg: "hub.graphite";
    readonly bg: "b.ground";
    readonly fgHex: "#565b62";
    readonly bgHex: "#f5f6f8";
    readonly kind: "text";
    readonly use: "Secondary text on client B's ground";
}, {
    readonly fg: "hub.graphite";
    readonly bg: "c.ground";
    readonly fgHex: "#565b62";
    readonly bgHex: "#f4f1ea";
    readonly kind: "text";
    readonly use: "Secondary text on client C's ground";
}, {
    readonly fg: "hub.graphite";
    readonly bg: "d.ground";
    readonly fgHex: "#565b62";
    readonly bgHex: "#e6e2d8";
    readonly kind: "text";
    readonly use: "Secondary text on client D's ground";
}, {
    readonly fg: "hub.graphite";
    readonly bg: "e.ground";
    readonly fgHex: "#565b62";
    readonly bgHex: "#f4f6fa";
    readonly kind: "text";
    readonly use: "Secondary text on client E's ground";
}, {
    readonly fg: "a.ink";
    readonly bg: "a.paper";
    readonly fgHex: "#151a18";
    readonly bgHex: "#eef0e9";
    readonly kind: "text";
    readonly use: "Body text";
}, {
    readonly fg: "a.steel";
    readonly bg: "a.paper";
    readonly fgHex: "#4a5550";
    readonly bgHex: "#eef0e9";
    readonly kind: "text";
    readonly use: "Secondary text";
}, {
    readonly fg: "a.paper";
    readonly bg: "a.green";
    readonly fgHex: "#eef0e9";
    readonly bgHex: "#1e4a3a";
    readonly kind: "text";
    readonly use: "App bar, primary button";
}, {
    readonly fg: "a.on-green";
    readonly bg: "a.green";
    readonly fgHex: "#d5ded8";
    readonly bgHex: "#1e4a3a";
    readonly kind: "text";
    readonly use: "App bar tabs";
}, {
    readonly fg: "a.on-green-dim";
    readonly bg: "a.green";
    readonly fgHex: "#cbd6cf";
    readonly bgHex: "#1e4a3a";
    readonly kind: "text";
    readonly use: "App bar note";
}, {
    readonly fg: "a.ink";
    readonly bg: "a.hold";
    readonly fgHex: "#151a18";
    readonly bgHex: "#f2c12e";
    readonly kind: "text";
    readonly use: "Hold tag strip";
}, {
    readonly fg: "a.hold-ink";
    readonly bg: "a.hold-2";
    readonly fgHex: "#5f4700";
    readonly bgHex: "#fbe9a8";
    readonly kind: "text";
    readonly use: "Hold tag body";
}, {
    readonly fg: "a.on-stop";
    readonly bg: "a.stop";
    readonly fgHex: "#ffffff";
    readonly bgHex: "#c92a1c";
    readonly kind: "text";
    readonly use: "E-stop label";
}, {
    readonly fg: "a.stop-ink";
    readonly bg: "a.paper";
    readonly fgHex: "#a12013";
    readonly bgHex: "#eef0e9";
    readonly kind: "text";
    readonly use: "Refusal text";
}, {
    readonly fg: "a.green-ink";
    readonly bg: "a.greenbar";
    readonly fgHex: "#1b4334";
    readonly bgHex: "#dde8db";
    readonly kind: "text";
    readonly use: "Ledger row";
}, {
    readonly fg: "a.ok";
    readonly bg: "a.paper";
    readonly fgHex: "#2f9a5f";
    readonly bgHex: "#eef0e9";
    readonly kind: "graphic";
    readonly use: "Running lamp";
}, {
    readonly fg: "b.ink";
    readonly bg: "b.ground";
    readonly fgHex: "#1f3354";
    readonly bgHex: "#f5f6f8";
    readonly kind: "text";
    readonly use: "Client B text";
}, {
    readonly fg: "b.ink";
    readonly bg: "b.mercury";
    readonly fgHex: "#1f3354";
    readonly bgHex: "#c9d2dc";
    readonly kind: "text";
    readonly use: "Client B text on mercury";
}, {
    readonly fg: "b.accent";
    readonly bg: "b.ground";
    readonly fgHex: "#b8402f";
    readonly bgHex: "#f5f6f8";
    readonly kind: "text";
    readonly use: "Client B accent text";
}, {
    readonly fg: "c.ink";
    readonly bg: "c.ground";
    readonly fgHex: "#262626";
    readonly bgHex: "#f4f1ea";
    readonly kind: "text";
    readonly use: "Client C text";
}, {
    readonly fg: "c.ink";
    readonly bg: "c.accent";
    readonly fgHex: "#262626";
    readonly bgHex: "#e46a1b";
    readonly kind: "text";
    readonly use: "Client C text on molten";
}, {
    readonly fg: "c.ink";
    readonly bg: "c.sand";
    readonly fgHex: "#262626";
    readonly bgHex: "#d9c9a3";
    readonly kind: "text";
    readonly use: "Client C text on sand";
}, {
    readonly fg: "d.ink";
    readonly bg: "d.ground";
    readonly fgHex: "#0f5257";
    readonly bgHex: "#e6e2d8";
    readonly kind: "text";
    readonly use: "Client D text";
}, {
    readonly fg: "d.ground";
    readonly bg: "d.ink";
    readonly fgHex: "#e6e2d8";
    readonly bgHex: "#0f5257";
    readonly kind: "text";
    readonly use: "Client D reversed";
}, {
    readonly fg: "d.ink";
    readonly bg: "d.accent";
    readonly fgHex: "#0f5257";
    readonly bgHex: "#b8893b";
    readonly kind: "logo";
    readonly use: "Teal with brass: the mark only, never text";
}, {
    readonly fg: "e.ink";
    readonly bg: "e.ground";
    readonly fgHex: "#1f4fbf";
    readonly bgHex: "#f4f6fa";
    readonly kind: "text";
    readonly use: "Client E text";
}, {
    readonly fg: "e.ground";
    readonly bg: "e.ink";
    readonly fgHex: "#f4f6fa";
    readonly bgHex: "#1f4fbf";
    readonly kind: "text";
    readonly use: "Client E reversed";
}, {
    readonly fg: "e.accent-text";
    readonly bg: "e.ground";
    readonly fgHex: "#c13a2f";
    readonly bgHex: "#f4f6fa";
    readonly kind: "text";
    readonly use: "Client E red text";
}, {
    readonly fg: "e.accent";
    readonly bg: "e.ground";
    readonly fgHex: "#d2463a";
    readonly bgHex: "#f4f6fa";
    readonly kind: "graphic";
    readonly use: "Client E red line in the mark";
}];
export declare const font: {
    readonly hub: "'Instrument Sans', ui-sans-serif, system-ui, sans-serif";
    readonly mono: "'Martian Mono', ui-monospace, 'SFMono-Regular', Menlo, monospace";
    readonly "a-display": "'Big Shoulders Display', 'Arial Narrow', ui-sans-serif, sans-serif";
    readonly "a-text": "'Barlow', ui-sans-serif, system-ui, sans-serif";
};
export declare const size: {
    readonly plate: "10.5px";
    readonly "plate-phone": "8.5px";
    readonly caption: "12px";
    readonly bar: "13px";
    readonly small: "14.5px";
    readonly body: "17px";
    readonly lead: "19px";
    readonly "lead-phone": "16.5px";
    readonly title: "24px";
    readonly heading: "46px";
    readonly "heading-phone": "32px";
    readonly display: "84px";
    readonly "display-phone": "50px";
};
export declare const leading: {
    readonly display: "0.95";
    readonly heading: "1.05";
    readonly snug: "1.25";
    readonly body: "1.5";
};
export declare const weight: {
    readonly regular: "400";
    readonly medium: "500";
    readonly semibold: "600";
    readonly bold: "700";
    readonly "a-display": "860";
};
export declare const tracking: {
    readonly display: "-0.035em";
    readonly heading: "-0.02em";
    readonly caps: "0.08em";
};
export declare const space: {
    readonly "1": "4px";
    readonly "2": "8px";
    readonly "3": "12px";
    readonly "4": "16px";
    readonly "5": "24px";
    readonly "6": "32px";
    readonly "7": "48px";
    readonly "8": "64px";
    readonly "9": "72px";
};
export declare const layout: {
    readonly measure: "1344px";
    readonly gutter: "48px";
    readonly "gutter-phone": "18px";
    readonly "chrome-height": "40px";
    readonly "phone-max": "899px";
};
export declare const focus: {
    readonly width: "3px";
    readonly offset: "3px";
    readonly radius: "2px";
};
/** Every custom property in css/tokens.css with the value written there. */
export declare const cssVars: {
    readonly "--fk-hub-ink": "#111315";
    readonly "--fk-hub-ink-2": "#1b1e21";
    readonly "--fk-hub-paper": "#f3f3f0";
    readonly "--fk-hub-paper-2": "#fbfbf9";
    readonly "--fk-hub-text-2": "#33373c";
    readonly "--fk-hub-graphite": "#565b62";
    readonly "--fk-hub-rule": "#cfd0cb";
    readonly "--fk-hub-signal": "#e0401f";
    readonly "--fk-hub-signal-text": "#b3301a";
    readonly "--fk-hub-signal-text-on-ink": "#ff7a5c";
    readonly "--fk-hub-on-ink": "#ecece7";
    readonly "--fk-hub-on-ink-2": "#c9ccd0";
    readonly "--fk-hub-on-ink-dim": "#a9adb2";
    readonly "--fk-hub-on-ink-faint": "#6a7077";
    readonly "--fk-plate-face-top": "#2a2e33";
    readonly "--fk-plate-face-bottom": "#1d2024";
    readonly "--fk-plate-edge": "#555b62";
    readonly "--fk-plate-text": "#f1f1ec";
    readonly "--fk-plate-screw-hi": "#9aa0a6";
    readonly "--fk-plate-screw-lo": "#4b5056";
    readonly "--fk-plate-slot": "#23262a";
    readonly "--fk-plate-ring": "var(--fk-hub-ink)";
    readonly "--fk-focus-on-light": "var(--fk-a-ink)";
    readonly "--fk-focus-on-dark": "var(--fk-a-hold)";
    readonly "--fk-a-ink": "#151a18";
    readonly "--fk-a-paper": "#eef0e9";
    readonly "--fk-a-paper-2": "#f8f9f5";
    readonly "--fk-a-steel": "#4a5550";
    readonly "--fk-a-rule": "#c5ccc3";
    readonly "--fk-a-green": "#1e4a3a";
    readonly "--fk-a-green-2": "#2f6450";
    readonly "--fk-a-green-ink": "#1b4334";
    readonly "--fk-a-on-green": "#d5ded8";
    readonly "--fk-a-on-green-dim": "#cbd6cf";
    readonly "--fk-a-hold": "#f2c12e";
    readonly "--fk-a-hold-2": "#fbe9a8";
    readonly "--fk-a-hold-ink": "#5f4700";
    readonly "--fk-a-stop": "#c92a1c";
    readonly "--fk-a-on-stop": "#ffffff";
    readonly "--fk-a-stop-ink": "#a12013";
    readonly "--fk-a-greenbar": "#dde8db";
    readonly "--fk-a-ok": "#2f9a5f";
    readonly "--fk-b-ink": "#1f3354";
    readonly "--fk-b-mercury": "#c9d2dc";
    readonly "--fk-b-accent": "#b8402f";
    readonly "--fk-b-ground": "#f5f6f8";
    readonly "--fk-c-ink": "#262626";
    readonly "--fk-c-accent": "#e46a1b";
    readonly "--fk-c-sand": "#d9c9a3";
    readonly "--fk-c-ground": "#f4f1ea";
    readonly "--fk-d-ink": "#0f5257";
    readonly "--fk-d-accent": "#b8893b";
    readonly "--fk-d-ground": "#e6e2d8";
    readonly "--fk-e-ink": "#1f4fbf";
    readonly "--fk-e-accent": "#d2463a";
    readonly "--fk-e-accent-text": "#c13a2f";
    readonly "--fk-e-ground": "#f4f6fa";
    readonly "--fk-font-hub": "'Instrument Sans', ui-sans-serif, system-ui, sans-serif";
    readonly "--fk-font-mono": "'Martian Mono', ui-monospace, 'SFMono-Regular', Menlo, monospace";
    readonly "--fk-font-a-display": "'Big Shoulders Display', 'Arial Narrow', ui-sans-serif, sans-serif";
    readonly "--fk-font-a-text": "'Barlow', ui-sans-serif, system-ui, sans-serif";
    readonly "--fk-size-plate": "10.5px";
    readonly "--fk-size-plate-phone": "8.5px";
    readonly "--fk-size-caption": "12px";
    readonly "--fk-size-bar": "13px";
    readonly "--fk-size-small": "14.5px";
    readonly "--fk-size-body": "17px";
    readonly "--fk-size-lead": "19px";
    readonly "--fk-size-lead-phone": "16.5px";
    readonly "--fk-size-title": "24px";
    readonly "--fk-size-heading": "46px";
    readonly "--fk-size-heading-phone": "32px";
    readonly "--fk-size-display": "84px";
    readonly "--fk-size-display-phone": "50px";
    readonly "--fk-leading-display": "0.95";
    readonly "--fk-leading-heading": "1.05";
    readonly "--fk-leading-snug": "1.25";
    readonly "--fk-leading-body": "1.5";
    readonly "--fk-weight-regular": "400";
    readonly "--fk-weight-medium": "500";
    readonly "--fk-weight-semibold": "600";
    readonly "--fk-weight-bold": "700";
    readonly "--fk-weight-a-display": "860";
    readonly "--fk-tracking-display": "-0.035em";
    readonly "--fk-tracking-heading": "-0.02em";
    readonly "--fk-tracking-caps": "0.08em";
    readonly "--fk-space-1": "4px";
    readonly "--fk-space-2": "8px";
    readonly "--fk-space-3": "12px";
    readonly "--fk-space-4": "16px";
    readonly "--fk-space-5": "24px";
    readonly "--fk-space-6": "32px";
    readonly "--fk-space-7": "48px";
    readonly "--fk-space-8": "64px";
    readonly "--fk-space-9": "72px";
    readonly "--fk-layout-measure": "1344px";
    readonly "--fk-layout-gutter": "48px";
    readonly "--fk-layout-gutter-phone": "18px";
    readonly "--fk-layout-chrome-height": "40px";
    readonly "--fk-layout-phone-max": "899px";
    readonly "--fk-focus-width": "3px";
    readonly "--fk-focus-offset": "3px";
    readonly "--fk-focus-radius": "2px";
};
export type ColorGroup = keyof typeof color;
export type ColorToken = {
    [G in ColorGroup]: `${G}.${keyof (typeof color)[G] & string}`;
}[ColorGroup];
