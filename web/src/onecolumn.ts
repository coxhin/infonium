import { useSyncExternalStore } from "react";

// Whether the app is one column, as the stylesheets tell it: there the page scrolls, and not the
// reader, and the column beside the reader is a drawer at the foot of the window.
const ONE_COLUMN = matchMedia("(width <= 64rem)");

function onChange(notify: () => void): () => void {
  ONE_COLUMN.addEventListener("change", notify);
  return () => ONE_COLUMN.removeEventListener("change", notify);
}

export function useOneColumn(): boolean {
  return useSyncExternalStore(onChange, () => ONE_COLUMN.matches);
}
