import type { KeyboardEvent, ReactNode } from "react";

// A tab of a row: its name, its id, the id of the panel it shows where that panel is drawn, what
// it says, and whether it can be chosen now.
export type RowTab<Name extends string> = {
  name: Name;
  tabId: string;
  panelId?: string;
  label: ReactNode;
  disabled?: boolean;
};

// How each key moves along a row of tabs: one tab back or on, or to its first or last.
const STEPS: Record<string, -1 | 1 | "first" | "last"> = {
  ArrowLeft: -1,
  ArrowRight: 1,
  Home: "first",
  End: "last",
};

// A row of tabs that answers the keyboard as tabs do. The keyboard enters the row on its chosen
// tab; ← and → choose the tab before and after it, round from either end, and Home and End the
// first and the last, passing over a tab that cannot be chosen now; the tab chosen takes the
// keyboard. A press chooses the tab pressed, the one chosen already too, or does what the row is
// told a press does, as a sheet's bar opens the sheet on the tab (sheet.tsx). The row of a sheet
// says whether the sheet is open.
export function TabRow<Name extends string>({
  className,
  label,
  tabs,
  chosen,
  onChoose,
  onPress = onChoose,
  expanded,
}: {
  className: string;
  label?: string;
  tabs: RowTab<Name>[];
  chosen: Name;
  onChoose: (name: Name) => void;
  onPress?: (name: Name) => void;
  expanded?: boolean;
}) {
  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const step = STEPS[event.key];
    if (step === undefined || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
      return;
    }
    const open = tabs.filter((tab) => tab.disabled !== true);
    const at = open.findIndex((tab) => tab.name === chosen);
    const next =
      step === "first"
        ? open[0]
        : step === "last"
          ? open[open.length - 1]
          : open[(at + step + open.length) % open.length];
    if (next === undefined) {
      return;
    }
    event.preventDefault();
    if (next.name !== chosen) {
      onChoose(next.name);
    }
    document.getElementById(next.tabId)?.focus();
  }

  return (
    <div className={className} role="tablist" aria-label={label} onKeyDown={onKeyDown}>
      {tabs.map((tab) => (
        <button
          key={tab.name}
          id={tab.tabId}
          type="button"
          role="tab"
          aria-selected={tab.name === chosen}
          aria-controls={tab.panelId}
          aria-expanded={expanded}
          tabIndex={tab.name === chosen ? 0 : -1}
          disabled={tab.disabled}
          onClick={() => onPress(tab.name)}
        >
          {tab.label}
        </button>
      ))}
    </div>
  );
}
