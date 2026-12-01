import "./sign.css";

// The signs on presses of the reader and the column beside it, drawn on a 20 by 20 grid: that a
// press folds that column, opens something under it, or does something again.
const DRAWINGS = {
  panel:
    "M5.25 4.25h9.5a2 2 0 0 1 2 2v7.5a2 2 0 0 1-2 2h-9.5a2 2 0 0 1-2-2v-7.5a2 2 0 0 1 2-2z" +
    "M12.25 4.25v11.5",
  chevron: "m5.75 8 4.25 4.25L14.25 8",
  again: "M15.75 10a5.75 5.75 0 1 1-1.7-4.07M15.75 3.75v3.5h-3.5",
};

// A sign stands beside words, or on a press that has a name, so it is not heard.
export function Sign({ name }: { name: keyof typeof DRAWINGS }) {
  return (
    <svg className={`sign sign-${name}`} viewBox="0 0 20 20" aria-hidden="true">
      <path d={DRAWINGS[name]} />
    </svg>
  );
}
