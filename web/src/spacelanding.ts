import { useLayoutEffect, useRef } from "react";
import { keysSoFar, nothingPressedYet, pressesSoFar } from "./keyboarding";
import type { Layer } from "./phone";
import type { Page } from "./spaces";

// Where the keyboard lands as another space or the settings page comes on show, when what held it
// is gone with the one left, or out of reach in it: never on the page itself. Come by a switch,
// as the switch, the rail and the way back from the settings are, it lands on the heading of the
// space; come by any other way, as a jump from another space, Back or Forward, on what that
// opened: in the reading space, the heading of the item open in the reader, and while the reader
// has none drawn, the item's row in the list, or the list's heading. While the sidebar is open
// over the page, it lands in that. What a space does with the keyboard itself as it comes on
// show, as the panel of a subscription and a note gone on from the other place of its editor do,
// it keeps. On the phone it lands so as another layer of a tab comes on show too: on the heading
// of the layer, a first layer's big title among them; on the reading tab's list, on the row of
// the item read last, where the list shows it.

// The links that move between the spaces: the switch's and the rail's to another space, the way
// back from the settings, and the phone's tabs. Followed, they keep the keyboard where it stands,
// or, where that went with the space switched from, send it to the heading of the space shown.
const SWITCH_LINKS =
  ':is(.space-switch, .rail) a[href]:not([aria-current="page"]), a.settings-back, .tab-bar a[href]';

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

// The heading of each space, or on the phone of the layer on show, or where none is drawn, as on
// the phone with a note open, what stands first in its place; tried in turn.
const HOME_TITLE = ".phone-home .home-title";
const HEADINGS: Record<Page, string[]> = {
  read: [HOME_TITLE, ".import-layer h2", ".library .list-head h2"],
  notes: [HOME_TITLE, ".notes-list > header h2", ".note-head .layer-back"],
  subscriptions: [HOME_TITLE, ".subscription-panel .panel-head h2", ".feeds-head h2"],
  settings: [HOME_TITLE, ".settings-title"],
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
// What stands in for the item on the phone's third layer while the reader draws it: ‹ at its head.
const ITEM_BACK = "main .layer-back";
// What a note on the phone's third layer lands on, once its editor has drawn its head: ‹ there.
const NOTE_BACK = ".note-head .layer-back";

// The row of an item in the reading list, which the list shows for the item read last.
function rowOf(itemId: string): string {
  return `.library li[data-item="${CSS.escape(itemId)}"] > a`;
}

// Whether a key or the pointer has been pressed since the counts were taken.
function pressedSince(counts: { presses: number; keys: number }): boolean {
  return pressesSoFar() !== counts.presses || keysSoFar() !== counts.keys;
}

function countsNow(): { presses: number; keys: number } {
  return { presses: pressesSoFar(), keys: keysSoFar() };
}
// How long the reader is waited for, to draw the item opened.
const ITEM_WAIT_MS = 10_000;

// Whether an element is out of sight in a pane that is, as the panes of a layer of the phone not on
// show are (phone.css).
function hiddenAway(element: Element): boolean {
  return getComputedStyle(element).visibility === "hidden";
}

// Whether the keyboard is on the page itself, or on what has gone from it or out of reach.
function keyboardLeft(): boolean {
  const held = document.activeElement;
  return (
    held === null ||
    held === document.body ||
    !held.isConnected ||
    held.closest("[inert]") !== null ||
    hiddenAway(held)
  );
}

function drawnIn(region: Element, selector: string): HTMLElement | undefined {
  for (const found of region.querySelectorAll<HTMLElement>(selector)) {
    if (found.getClientRects().length > 0 && !hiddenAway(found)) {
      return found;
    }
  }
  return undefined;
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
// list has drawn that, on the list's heading, or on the phone on ‹ at the item's head; it goes on
// to the row once that is drawn, and to the item's heading once that is, unless it has been
// moved, or a key or the pointer pressed, meanwhile. The reader may draw the item in a pane it
// makes anew, which takes ‹ from the page and leaves the keyboard on the page itself: that is no
// move of the reader's, and the keyboard lands again. Returns what stops the wait.
function waitForItem(region: Element, first: HTMLElement): () => void {
  const counts = countsNow();
  let standIn = first;
  const drawing = new MutationObserver(() => {
    const held = document.activeElement;
    const lost = !standIn.isConnected && (held === null || held === document.body);
    if ((held !== standIn && !lost) || pressedSince(counts)) {
      stop();
      return;
    }
    const heading = drawnIn(region, ITEM_HEADING);
    if (heading !== undefined) {
      stop();
      landOn(heading);
      return;
    }
    const next = drawnIn(region, ITEM_ROW) ?? (lost ? drawnIn(region, ITEM_BACK) : undefined);
    if (next !== undefined && next !== standIn) {
      landOn(next);
      standIn = next;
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

// On the phone the keyboard waits for what a layer draws after it comes on show, as a note's head
// once its editor is drawn, and lands on it; where that is drawn anew, as the head is once the
// note has been read, which leaves the keyboard on the page itself, it lands again. It waits so
// unless the keyboard has been put somewhere meanwhile, or a key or the pointer pressed. Returns
// what stops the wait.
function waitFor(region: Element, selector: string, first: HTMLElement | undefined): () => void {
  const counts = countsNow();
  let landed = first;
  const drawing = new MutationObserver(() => {
    const held = document.activeElement;
    const lost =
      landed !== undefined && !landed.isConnected && (held === null || held === document.body);
    const moved = landed === undefined ? !keyboardLeft() : held !== landed && !lost;
    if (moved || pressedSince(counts)) {
      stop();
      return;
    }
    const found = landed === undefined || lost ? drawnIn(region, selector) : undefined;
    if (found !== undefined) {
      landOn(found);
      landed = found;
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
function land(
  page: Page,
  switched: boolean,
  itemOpen: boolean,
  readLast: string | undefined,
  layer: Layer | undefined,
): (() => void) | undefined {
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
    const standIn = item ?? drawnIn(region, ITEM_ROW) ?? heading ?? drawnIn(region, ITEM_BACK);
    if (standIn !== undefined) {
      landOn(standIn);
      return item === undefined ? waitForItem(region, standIn) : undefined;
    }
  }
  if (page === "notes" && layer === 3) {
    const back = drawnIn(region, NOTE_BACK);
    if (back !== undefined) {
      landOn(back);
    }
    return waitFor(region, NOTE_BACK, back);
  }
  const row =
    page === "read" && layer === 2
      ? (drawnIn(region, ITEM_ROW) ??
        (readLast === undefined ? undefined : drawnIn(region, rowOf(readLast))))
      : undefined;
  const target = row ?? heading;
  if (target !== undefined) {
    landOn(target);
  }
  return undefined;
}

// Where the keyboard lands once the add panel has added something and closed, as a jump to the
// reading space lands it: on the heading of the item opened, or for a subscription selected, on
// the list's heading; in the sidebar while that is open over the page. It lands once the window's
// new address is drawn, which the panel sets as it closes.
export function landAfterAdding(itemOpen: boolean): void {
  setTimeout(() => land("read", false, itemOpen, undefined, undefined));
}

// As the page on show changes; not as the app opens, nor before anything has been pressed, where
// the keyboard has been nowhere yet. It lands once what came on show has done with the keyboard
// what it does itself, in this drawing or in one it began, as the notes space does with a note
// handed over from beside the reader. The reading space is landed in at once as well, before the
// editor of a note handed over from the notes space is drawn beside the reader, which would take
// the keyboard from what the jump opened; where what it landed on is drawn anew meanwhile, as the
// list's heading is for a selection the address names, it lands again. On the phone it lands as
// the layer on show changes too, on the reading tab's list on the row of the item open last.
export function useKeyboardLanding(
  page: Page,
  itemId: string | undefined,
  layer: Layer | undefined,
): void {
  const at = `${page}|${layer ?? ""}`;
  const before = useRef(at);
  const open = useRef(itemId !== undefined);
  open.current = itemId !== undefined;
  const readLast = useRef(itemId);
  readLast.current = itemId ?? readLast.current;
  useLayoutEffect(() => {
    if (before.current === at) {
      return undefined;
    }
    before.current = at;
    const switched = cameBySwitch;
    let stopWaiting: (() => void) | undefined;
    const landNow = () => {
      if (!nothingPressedYet() && keyboardLeft()) {
        stopWaiting?.();
        stopWaiting = land(page, switched, open.current, readLast.current, layer);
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
  }, [at]);
}
