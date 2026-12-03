import { useWords, type Words } from "./words";
import "./heard.css";
import "./newmarks.css";

const NEW_ITEMS: Words<(count: number) => string> = {
  zh: (count) => `${count} 条新条目`,
  en: (count) => (count === 1 ? "1 new item" : `${count} new items`),
};
const COMMA: Words = { zh: "，", en: ", " };
const NEW: Words = { zh: "（新）", en: " (new)" };

// How many new items there are, as a small count beside a name; a screen reader hears what it
// counts.
export function NewCount({ count }: { count: number }) {
  const say = useWords();
  return (
    <span className="new-count" title={say(NEW_ITEMS)(count)}>
      <span aria-hidden="true">{count}</span>
      <span className="heard">
        {say(COMMA)}
        {say(NEW_ITEMS)(count)}
      </span>
    </span>
  );
}

// The mark of a new item, before its title, which a line never parts from the title's first
// letter; a screen reader hears it after the title.
export function NewDot() {
  return (
    <span className="new-dot" aria-hidden="true">
      {"●⁠"}
    </span>
  );
}

export function NewHeard() {
  const say = useWords();
  return <span className="heard">{say(NEW)}</span>;
}
