import type { KeyboardEvent } from "react";

// A choice among a few, as a track of parts, one chosen. The arrows move the keyboard among them,
// Tab takes it to the one chosen, and a press chooses.
export function Parts<Value extends string | boolean>({
  labelledBy,
  describedBy,
  parts,
  chosen,
  onChoose,
}: {
  labelledBy: string;
  describedBy?: string;
  parts: { value: Value; name: string; lang?: string }[];
  chosen: Value;
  onChoose: (value: Value) => void;
}) {
  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    const buttons = [...event.currentTarget.querySelectorAll<HTMLElement>("button")];
    const at = buttons.indexOf(document.activeElement as HTMLElement);
    const steps: Record<string, number | undefined> = {
      ArrowRight: at + 1,
      ArrowDown: at + 1,
      ArrowLeft: at - 1,
      ArrowUp: at - 1,
      Home: 0,
      End: buttons.length - 1,
    };
    const step = steps[event.key];
    if (step !== undefined) {
      event.preventDefault();
      buttons[(step + buttons.length) % buttons.length]?.focus();
    }
  }
  return (
    <div
      className="seg"
      role="radiogroup"
      aria-labelledby={labelledBy}
      aria-describedby={describedBy}
      onKeyDown={onKeyDown}
    >
      {parts.map(({ value, name, lang }) => (
        <button
          key={String(value)}
          type="button"
          role="radio"
          lang={lang}
          aria-checked={value === chosen}
          tabIndex={value === chosen ? 0 : -1}
          onClick={() => onChoose(value)}
        >
          {name}
        </button>
      ))}
    </div>
  );
}
