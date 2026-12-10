import { useCallback, useEffect, useRef, useState } from "react";
import { openedFrom } from "./menu";
import { useRememberedFolding } from "./remembered";
import { useOneColumn, useRoomForFour } from "./windowwidth";

// How wide the window is, as the layout of the app tells it: wide enough for four columns, the
// width at which the sidebar is a rail by default, and the width of one column.
export type Width = "wide" | "middle" | "narrow";

export const SHORTCUT_NAME = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘\\" : "Ctrl+\\";

function isShortcut(event: KeyboardEvent): boolean {
  return (event.ctrlKey || event.metaKey) && (event.key === "\\" || event.code === "Backslash");
}

// Where the keyboard goes once the sidebar has changed its form: to the control that changes it
// back, or to the one that opened it.
const UNFOLD_CONTROL = ".rail-unfold";
const FOLD_CONTROL = ".sidebar-fold";
// The press that opens the sidebar of what is on show: the rail's lit sign, or in one column ☰ at
// the head of the space on show.
const OPENER_NOW =
  '.rail [aria-current="page"][aria-expanded], .space[data-shown="true"] .sidebar-opener';

// The press that opens the sidebar over what is on show, for what the sidebar laid over the page
// opens as it closes, as the add panel: the keyboard goes back to that press from it.
export function sidebarOpenerNow(): HTMLElement | null {
  return document.querySelector<HTMLElement>(OPENER_NOW);
}

export type SidebarLayout = {
  width: Width;
  // Shown as a column of its own.
  pinned: boolean;
  // Shown over the list column, or in one column over the page.
  overlaid: boolean;
  open: (opener: HTMLElement) => void;
  // Puts the sidebar over the page away; the keyboard goes back where it was when it opened.
  close: () => void;
  fold: () => void;
  unfold: () => void;
};

// Whether the keyboard is in a part of the app, or in a popup that was opened from it, which goes
// when it goes.
function holdsKeyboard(part: string): boolean {
  return Boolean(openedFrom(document.activeElement)?.closest(part));
}

// The keyboard, where it was in a part of the sidebar that a change of form takes away, goes to
// the control that changes it back; anywhere else, as in the reader, it stays.
function focusSoonFrom(going: string, selector: string) {
  if (holdsKeyboard(going)) {
    requestAnimationFrame(() => document.querySelector<HTMLElement>(selector)?.focus());
  }
}

// The sidebar is a column at 100rem and wider and a rail below that, unless the reader folded or
// unfolded it, which the browser remembers and which holds at every width wider than 64rem. Over
// that, the rail or a button opens it over the page, until Escape, a press outside it or a
// selection closes it. In one column it is only ever over the page. Ctrl+\ (⌘\) folds and
// unfolds it, or, in one column, opens and closes it.
export function useSidebarLayout(): SidebarLayout {
  const oneColumn = useOneColumn();
  const roomForFour = useRoomForFour();
  const width: Width = roomForFour ? "wide" : oneColumn ? "narrow" : "middle";
  const [folding, setFolding] = useRememberedFolding();
  const [overlaid, setOverlaid] = useState(false);
  const opener = useRef<HTMLElement>(undefined);
  const pinned =
    width !== "narrow" && (folding ?? (width === "wide" ? "unfolded" : "folded")) === "unfolded";

  const open = useCallback((from: HTMLElement) => {
    opener.current = from;
    setOverlaid(true);
  }, []);

  const close = useCallback(() => {
    setOverlaid(false);
    const back = opener.current;
    opener.current = undefined;
    // The keyboard was in the sidebar, which goes: it goes back to what opened it, or, where a
    // switch made in the sidebar has taken that away or out of reach with its space, to the press
    // that opens the sidebar of what is on show now.
    if (holdsKeyboard(".sidebar")) {
      const reachable = back?.isConnected === true && back.closest("[inert]") === null;
      (reachable ? back : document.querySelector<HTMLElement>(OPENER_NOW))?.focus({
        preventScroll: true,
      });
    }
  }, []);

  const fold = useCallback(() => {
    setOverlaid(false);
    if (width === "narrow") {
      opener.current?.focus({ preventScroll: true });
      opener.current = undefined;
      return;
    }
    focusSoonFrom(".sidebar", UNFOLD_CONTROL);
    setFolding("folded");
  }, [width]);

  const unfold = useCallback(() => {
    if (width === "narrow") {
      return;
    }
    focusSoonFrom(".rail, .sidebar", FOLD_CONTROL);
    setOverlaid(false);
    opener.current = undefined;
    setFolding("unfolded");
  }, [width]);

  // The sidebar over the page goes when the window takes another layout.
  useEffect(() => setOverlaid(false), [width, pinned]);

  useEffect(() => {
    const keyed = (event: KeyboardEvent) => {
      if (!isShortcut(event) || event.isComposing) {
        return;
      }
      event.preventDefault();
      if (width === "narrow") {
        if (overlaid) {
          close();
        } else if (document.activeElement instanceof HTMLElement) {
          open(document.activeElement);
        }
      } else if (pinned) {
        fold();
      } else {
        unfold();
      }
    };
    addEventListener("keydown", keyed);
    return () => removeEventListener("keydown", keyed);
  }, [width, pinned, overlaid, open, close, fold, unfold]);

  return { width, pinned, overlaid, open, close, fold, unfold };
}
