import { useWords, type Words } from "./words";
import "./heard.css";
import "./newmarks.css";

const NEW: Words = { zh: "（新）", en: " (new)" };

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
