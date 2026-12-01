import { useSyncExternalStore } from "react";

// A hook that tells whether the window is as wide as a condition says, as it is now. What it tells is
// told everywhere at once, so that the whole app takes its other layout in one drawing: what one part
// hands the keyboard to, as it goes, another has drawn by then.
function widthHook(condition: string): () => boolean {
  const asked = matchMedia(condition);
  const told = new Set<() => void>();
  asked.addEventListener("change", () => told.forEach((notify) => notify()));
  const onChange = (notify: () => void) => {
    told.add(notify);
    return () => told.delete(notify);
  };
  return () => useSyncExternalStore(onChange, () => asked.matches);
}

// Whether the app is one column, as the stylesheets tell it: there the page scrolls, and not the
// reader, and the column beside the reader is a drawer at the foot of the window.
export const useOneColumn = widthHook("(width <= 64rem)");

// Whether the window has room for the four columns of the app, the sidebar unfolded, until the reader
// chooses.
export const useRoomForFour = widthHook("(width >= 100rem)");

// Whether the window has room for the column beside the reader until the reader chooses.
export const useRoomBeside = widthHook("(width >= 75rem)");
