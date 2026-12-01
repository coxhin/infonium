import { useSyncExternalStore } from "react";

// A hook that tells whether the window is as wide as a condition says, as it is now.
function widthHook(condition: string): () => boolean {
  const asked = matchMedia(condition);
  const onChange = (notify: () => void) => {
    asked.addEventListener("change", notify);
    return () => asked.removeEventListener("change", notify);
  };
  return () => useSyncExternalStore(onChange, () => asked.matches);
}

// Whether the app is one column, as the stylesheets tell it: there the page scrolls, and not the
// reader, and the column beside the reader is a drawer at the foot of the window.
export const useOneColumn = widthHook("(width <= 64rem)");

// Whether the window has room for the column beside the reader until the reader chooses.
export const useRoomBeside = widthHook("(width >= 75rem)");
