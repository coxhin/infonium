// What tells a formula in the page from text: the element that draws it carries its LaTeX in
// this attribute, and the code that resolves anchors takes that element for one piece of the
// block's text, its LaTeX, every offset of which lies at the element. It stands apart from the
// formulas (formula.tsx), so that what tells a formula needs nothing of what draws one.
export const FORMULA_ATTRIBUTE = "data-latex";
