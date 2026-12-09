import { useLayoutEffect, useRef } from "react";
import { nothingPressedYet, pressesSoFar } from "./keyboarding";
import type { Page } from "./spaces";

// Where the keyboard lands as another space or the settings page comes on show, when what held it
// is gone with the one left, or out of reach in it: never on the page itself. Come by a switch,
// as the switch, the rail and the way back from the settings are, it lands on the heading of the
// space; come by any other way, as a jump from another space, Back or Forward, on what that
// opened: in the reading space, the heading of the item open in the reader, and while the reader
// has none drawn, the item's row in the list, or the list's heading. While the sidebar is open
// over the page, it lands in that. What a space does with the keyboard itself as it comes on
// show, as the panel of a subscription and a note gone on from the other place of its editor do,
// it keeps.

// The links that move between the spaces: the switch's and the rail's to another space, and the
// way back from the settings. Followed, they keep the keyboard where it stands, or, where that
// went with the space switched from, send it to the heading of the space shown.
const SWITCH_LINKS =
  ':is(.space-switch, .rail) a[href]:not([aria-current="page"]), a.settings-back';

// Whether the last press since the window's address last changed was a click that follows one of
// those links here, as Enter on it makes one too; and whether the address last changed after
// such a click. It is told by the press, not by where the keyboard went: a link pressed takes the
// keyboard in Chrome, and not in Safari. Each press of the pointer starts anew, and a click with a
// key held opens the link elsewhere; Back and Forward come after none.
let switchClicked = false;
let cameBySwitch = false;
document.addEventListener(
  "pointerdown",
  () => {
    switchClicked = false;
  },
  true,
);
document.addEventListener(
  "click",
  (event) => {
    switchClicked =
      event.target instanceof Element &&
      event.target.closest(SWITCH_LINKS) !== null &&
      event.button === 0 &&
      !(event.ctrlKey || event.metaKey || event.shiftKey || event.altKey);
  },
  true,
);
// Listened to as this module is read, before any part of the app listens to the address
// (links.ts): each change is heard here before the app draws it.
addEventListener("hashchange", () => {
  cameBySwitch = switchClicked;
  switchClicked = false;
});

// The heading of each space, or where it is not drawn, as in one column with a note open, what
// stands first in its place; tried in turn.
const HEADINGS: Record<Page, string[]> = {
  read: [".library .list-head h2"],
  notes: [".notes-list > header h2", ".notes-back"],
  subscriptions: [".subscription-panel .panel-head h2", ".feeds-head h2"],
  settings: [".settings-title"],
};
// The sidebar laid over the page stays open as another space or the settings page comes on show,
// now the sidebar of that: the keyboard lands in it, on what it selects there, as the sidebar
// takes the keyboard to as it opens, or on the switch's mark of the space on show.
const OVER_THE_PAGE = '.sidebar[data-overlaid="true"]';
const SELECTED_THERE = ':is(.sidebar-tree [tabindex="0"], [aria-current="true"])';
const IN_THE_SIDEBAR_OVER_THE_PAGE = [
  `${OVER_THE_PAGE} .sidebar-space[data-shown="true"] ${SELECTED_THERE}`,
  `${OVER_THE_PAGE} .space-switch [aria-current="page"]`,
  `${OVER_THE_PAGE} .settings-back`,
];
const ITEM_HEADING = "main .reader :is(h1, h2, h3, h4, h5, h6)";
const ITEM_ROW = '.library li[data-item] > a[aria-current="true"]';
// How long the reader is waited for, to draw the item opened.
const ITEM_WAIT_MS = 10_000;

// Whether the keyboard is on the page itself, or on what has gone from it or out of reach.
function keyboardLeft(): boolean {
  const held = document.activeElement;
  return (
    held === null ||
    held === document.body ||
    !held.isConnected ||
    held.closest("[inert]") !== null
  );
}

function drawnIn(region: Element, selector: string): HTMLElement | undefined {
  const found = region.querySelector<HTMLElement>(selector);
  return found !== null && found.getClientRects().length > 0 ? found : undefined;
}

function firstDrawn(region: Element, selectors: string[]): HTMLElement | undefined {
  for (const selector of selectors) {
    const found = drawnIn(region, selector);
    if (found !== undefined) {
      return found;
    }
  }
  return undefined;
}

// A heading takes the keyboard without being reached by Tab; the window stays where it stood.
function landOn(target: HTMLElement): void {
  if (target.tabIndex < 0 && !target.hasAttribute("tabindex")) {
    target.tabIndex = -1;
  }
  target.focus({ preventScroll: true });
}

// While the reader draws the item, the keyboard stands in for it on the item's row, or until the
// list has drawn that, on the list's heading; it goes on to the row once that is drawn, and to the
// item's heading once that is, unless it has been moved, or the pointer pressed, meanwhile.
// Returns what stops the wait.
function waitForItem(region: Element, first: HTMLElement): () => void {
  const pressedThen = pressesSoFar();
  let standIn = first;
  const drawing = new MutationObserver(() => {
    if (document.activeElement !== standIn || pressesSoFar() !== pressedThen) {
      stop();
      return;
    }
    const heading = drawnIn(region, ITEM_HEADING);
    if (heading !== undefined) {
      stop();
      landOn(heading);
      return;
    }
    const row = drawnIn(region, ITEM_ROW);
    if (row !== undefined && row !== standIn) {
      landOn(row);
      standIn = row;
    }
  });
  const timer = setTimeout(() => stop(), ITEM_WAIT_MS);
  function stop() {
    drawing.disconnect();
    clearTimeout(timer);
  }
  drawing.observe(region, { childList: true, subtree: true });
  return stop;
}

// Lands the keyboard in what is on show; returns what stops a wait it began.
function land(page: Page, switched: boolean, itemOpen: boolean): (() => void) | undefined {
  const overThePage = firstDrawn(document.body, IN_THE_SIDEBAR_OVER_THE_PAGE);
  if (overThePage !== undefined) {
    landOn(overThePage);
    return undefined;
  }
  const region = document.querySelector(`.app > .space[data-space="${page}"]`);
  if (region === null) {
    return undefined;
  }
  const heading = firstDrawn(region, HEADINGS[page]) ?? drawnIn(region, ":is(h1, h2)");
  if (page === "read" && !switched && itemOpen) {
    const item = drawnIn(region, ITEM_HEADING);
    const standIn = item ?? drawnIn(region, ITEM_ROW) ?? heading;
    if (standIn !== undefined) {
      landOn(standIn);
      return item === undefined ? waitForItem(region, standIn) : undefined;
    }
  }
  if (heading !== undefined) {
    landOn(heading);
  }
  return undefined;
}

// Where the keyboard lands once the add panel has added something and closed, as a jump to the
// reading space lands it: on the heading of the item opened, or for a subscription selected, on
// the list's heading; in the sidebar while that is open over the page. It lands once the window's
// new address is drawn, which the panel sets as it closes.
export function landAfterAdding(itemOpen: boolean): void {
  setTimeout(() => land("read", false, itemOpen));
}

// As the page on show changes; not as the app opens, nor before anything has been pressed, where
// the keyboard has been nowhere yet. It lands once what came on show has done with the keyboard
// what it does itself, in this drawing or in one it began, as the notes space does with a note
// handed over from beside the reader. The reading space is landed in at once as well, before the
// editor of a note handed over from the notes space is drawn beside the reader, which would take
// the keyboard from what the jump opened; where what it landed on is drawn anew meanwhile, as the
// list's heading is for a selection the address names, it lands again.
export function useKeyboardLanding(page: Page, itemOpen: boolean): void {
  const before = useRef(page);
  const open = useRef(itemOpen);
  open.current = itemOpen;
  useLayoutEffect(() => {
    if (before.current === page) {
      return undefined;
    }
    before.current = page;
    const switched = cameBySwitch;
    let stopWaiting: (() => void) | undefined;
    const landNow = () => {
      if (!nothingPressedYet() && keyboardLeft()) {
        stopWaiting?.();
        stopWaiting = land(page, switched, open.current);
      }
    };
    if (page === "read") {
      landNow();
    }
    const timer = setTimeout(landNow);
    return () => {
      clearTimeout(timer);
      stopWaiting?.();
    };
  }, [page]);
}
