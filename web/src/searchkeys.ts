import { useEffect, useSyncExternalStore, type KeyboardEvent } from "react";

// The keys of the search: / that brings the keyboard to the box from wherever nothing takes
// typed words, and the keys of the box and its panel. ↑ and ↓ mark a row, Enter opens it, Tab
// goes round the box and the panel's presses, and Escape leaves the search. A key an input method
// takes while it composes is left to it.

export const SEARCH_KEY = "/";
// What takes typed words, where / is a character typed and not the way to the search.
const TYPED_IN = 'input, textarea, select, [contenteditable="true"], .popup';
// The key code a browser gives a key that an input method takes while it composes, as Safari does
// to the key that ends the composing.
const COMPOSING_KEY_CODE = 229;

// Whether the search was asked for by / and no box has taken the keyboard for it yet.
let asked = false;
const listeners = new Set<() => void>();

function onAsked(notify: () => void): () => void {
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
  };
}

function tellAsked(now: boolean): void {
  asked = now;
  listeners.forEach((notify) => notify());
}

// The search is asked for: the box on show takes the keyboard, and opens its panel.
export function askSearch(): void {
  tellAsked(true);
}

// The box on show takes the search when it is asked for.
export function useSearchAsked(take: () => void): void {
  const askedNow = useSyncExternalStore(onAsked, () => asked);
  useEffect(() => {
    if (askedNow) {
      tellAsked(false);
      take();
    }
  }, [askedNow]);
}

// Whether a key pressed with the keyboard where it is goes to the search: / where nothing takes
// typed words.
export function asksSearch(event: globalThis.KeyboardEvent): boolean {
  const target = document.activeElement;
  return (
    event.key === SEARCH_KEY &&
    !event.ctrlKey &&
    !event.metaKey &&
    !event.altKey &&
    !composes(event) &&
    !event.defaultPrevented &&
    !(target instanceof Element && target.closest(TYPED_IN) !== null)
  );
}

function composes(event: globalThis.KeyboardEvent): boolean {
  return event.isComposing || event.keyCode === COMPOSING_KEY_CODE;
}

// What the box's keys do.
export type SearchKeyActions = {
  open: boolean;
  // Drawn over the rail, the box goes with Escape even with the panel closed.
  floating: boolean;
  openPanel: () => void;
  move: (step: number) => void;
  openMarked: () => void;
  leave: () => void;
  tab: (backwards: boolean) => void;
  toField: () => void;
};

function moved(key: string): number | undefined {
  return key === "ArrowDown" ? 1 : key === "ArrowUp" ? -1 : undefined;
}

export function onFieldKey(event: KeyboardEvent<HTMLInputElement>, keys: SearchKeyActions): void {
  if (composes(event.nativeEvent)) {
    return;
  }
  const step = moved(event.key);
  if (step !== undefined) {
    event.preventDefault();
    if (keys.open) {
      keys.move(step);
    } else {
      keys.openPanel();
    }
  } else if (event.key === "Enter" && keys.open) {
    event.preventDefault();
    keys.openMarked();
  } else if (event.key === "Escape" && (keys.open || keys.floating)) {
    event.preventDefault();
    event.stopPropagation();
    keys.leave();
  } else if (event.key === "Tab" && keys.open) {
    event.preventDefault();
    keys.tab(event.shiftKey);
  }
}

// On a press of the panel, ↑ and ↓ still move the mark, and give the keyboard back to the box.
export function onPanelKey(event: KeyboardEvent<HTMLDivElement>, keys: SearchKeyActions): void {
  if (composes(event.nativeEvent)) {
    return;
  }
  const step = moved(event.key);
  if (step !== undefined) {
    event.preventDefault();
    keys.toField();
    keys.move(step);
  } else if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    keys.leave();
  } else if (event.key === "Tab") {
    event.preventDefault();
    keys.tab(event.shiftKey);
  }
}
