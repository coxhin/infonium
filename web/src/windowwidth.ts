import { useEffect, useSyncExternalStore } from "react";

// Whoever is told that the window has become as wide as a condition here says, or is so no more.
// Whichever condition it is, all of them are told at once, so that the whole app takes its other
// layout in one drawing, also where the window passes several limits at once: what one part hands
// the keyboard to, as it goes, another has drawn by then, and none goes that only a limit on the way
// would take away.
const told = new Set<() => void>();

function onChange(notify: () => void): () => void {
  told.add(notify);
  return () => told.delete(notify);
}

// A hook that tells whether the window is as wide as a condition says, as it is now.
function widthHook(condition: string): () => boolean {
  const asked = matchMedia(condition);
  asked.addEventListener("change", () => told.forEach((notify) => notify()));
  return () => useSyncExternalStore(onChange, () => asked.matches);
}

// Acts as the window passes one of the limits: what is set then is drawn together with the app's
// other layout.
export function useWidthPassed(act: () => void): void {
  useEffect(() => onChange(act));
}

// Whether the app is one column, as the stylesheets tell it: there the page scrolls, and not the
// reader, the column beside the reader is a sheet at the foot of the window, and a popup rises
// from there as an action sheet.
const ONE_COLUMN = "(width <= 64rem)";
export const useOneColumn = widthHook(ONE_COLUMN);

// The same as it is now, also before the app has taken its other layout.
export function isOneColumn(): boolean {
  return matchMedia(ONE_COLUMN).matches;
}

// Whether the window has room for the four columns of the app, the sidebar unfolded, until the reader
// chooses.
export const useRoomForFour = widthHook("(width >= 100rem)");

// Whether the window has room for the column beside the reader until the reader chooses.
const ROOM_BESIDE = "(width >= 75rem)";
export const useRoomBeside = widthHook(ROOM_BESIDE);

// The same as it is now, also before the app has taken its other layout.
export function isRoomBeside(): boolean {
  return matchMedia(ROOM_BESIDE).matches;
}

// Whether the column beside the reader has an edge to point at and press, as the stylesheet tells
// it (side.css): in the wide layout, where there is a mouse or a trackpad. Under fingers alone a
// press in the reader's bar folds the column instead (sidefold.tsx).
export const useSideEdge = widthHook("(width > 64rem) and (any-hover: hover)");
