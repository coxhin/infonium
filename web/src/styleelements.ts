import type { Style } from "./client";

// The element that draws each style of a mark, in the reader's own text and in a kept page, whose
// agent writes a translation's styles in these elements alone.
export const STYLE_ELEMENTS: Record<Style, string> = {
  strong: "strong",
  emphasis: "em",
  underline: "u",
  code: "code",
  subscript: "sub",
  superscript: "sup",
};
