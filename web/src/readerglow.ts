import { Glow, glowColour, levelRules } from "./glowing";
import { READER } from "./scrolling";

// The reader's own glow, drawn in its window in --glow, which tokens.css names among the
// reader's colours, over the reader's words and over citations in the note editor when the
// reader presses a passage in the note's sheet.
const GLOW_PREFIX = "anchor";
const readerGlow = new Glow({ registry: CSS.highlights, Highlight });
const rules = new CSSStyleSheet();
rules.replaceSync(
  levelRules(
    GLOW_PREFIX,
    (strength) => `background-color: ${glowColour("var(--glow)", strength)}; color: inherit;`,
    `:is(${READER}, .notes-middle)`,
  ),
);
document.adoptedStyleSheets = [...document.adoptedStyleSheets, rules];

// Ends the glow on show, if one is.
export function endGlow(): void {
  readerGlow.end();
}

// Makes the words of the ranges glow, and ends the glow before it.
export function glowOver(ranges: Range[]): void {
  readerGlow.begin(ranges, GLOW_PREFIX);
}

// Puts the glow on show over these ranges instead, as far as it has come.
export function relight(ranges: Range[]): void {
  readerGlow.relight(ranges);
}
