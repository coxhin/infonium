import {
  createContext,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { CANCEL } from "./commonwords";
import { hearingAll } from "./hearing";
import { isOneColumn } from "./windowwidth";
import { useWords } from "./words";
import "./menu.css";

// Where a popup opens: under the control that opened it, or, for one opened by a press of the
// pointer's other button, where that press was. The keyboard goes back to the control when the
// popup is left by a key. Under a control it keeps to the control's left edge, or to its right
// one, from which it reaches left, over the pane the control stands at the end of. A control that
// toggles its popup answers a press on itself, which closes what it opened; a press on any other
// control is one outside.
export type Opening = {
  opener: HTMLElement;
  at: { x: number; y: number } | undefined;
  edge: "left" | "right";
  toggled: boolean;
};

// How far a popup keeps from the edges of the window, in pixels.
const MARGIN = 8;
// How long after a question rises as an action sheet the presses that answer it are not heard, in
// milliseconds: the second press of a double press, made where the first was, as on the menu's row
// that asked the question, falls on the row that answers it in the same place.
const UNHEARD_MS = 500;
// The presses that answer a question, 取消 apart.
const ANSWERS = ".choices > button";
const MENU_ITEM = '[role^="menuitem"]:not([aria-disabled="true"])';
// What Tab moves to in a dialog: its fields and presses, in the order they stand, but for those
// that the arrows reach.
const TABBABLE =
  ':is(button, input, select, textarea, a[href], [tabindex]):not(:disabled, [tabindex="-1"])';

export function openingAt(opener: HTMLElement): Opening {
  return { opener, at: undefined, edge: "left", toggled: false };
}

export function togglingAt(opener: HTMLElement, edge: Opening["edge"]): Opening {
  return { opener, at: undefined, edge, toggled: true };
}

// A context menu that a key opened (the context menu key, or Shift+F10 where the browser makes
// one of it) comes at no place of the pointer's, and stands under the control.
export function openingOfContextMenu(opener: HTMLElement, x: number, y: number): Opening {
  return { ...openingAt(opener), at: x === 0 && y === 0 ? undefined : { x, y } };
}

// Puts the popup under the place it opens at, or above it where the window has no room below,
// never past an edge of the window. A control that toggles its popup is not covered by it: where
// neither side has the room, the popup takes the roomier one, and scrolls inside itself. It is
// placed before it is first drawn, so that it is never seen elsewhere, and is visible, and so can
// take the keyboard, from the start. It opens from its corner nearest that place, downwards or
// upwards as it stands (menu.css); the stylesheet starts its opening once it is told which, so that
// it is measured here at its own size.
function place(popup: HTMLElement, opening: Opening): void {
  popup.style.maxHeight = `${innerHeight - 2 * MARGIN}px`;
  const { width, height } = popup.getBoundingClientRect();
  const box = opening.opener.getBoundingClientRect();
  const { x, below, above } =
    opening.at === undefined
      ? { x: box[opening.edge], below: box.bottom + 2, above: box.top - 2 }
      : { x: opening.at.x, below: opening.at.y, above: opening.at.y };
  const room = { below: innerHeight - MARGIN - below, above: above - MARGIN };
  const downwards = height <= room.below || (opening.toggled && room.below >= room.above);
  if (opening.toggled) {
    popup.style.maxHeight = `${downwards ? room.below : room.above}px`;
  }
  const top = downwards ? below : above - Math.min(height, room.above);
  const wanted = opening.edge === "left" ? x : x - width;
  const left = Math.max(MARGIN, Math.min(wanted, innerWidth - width - MARGIN));
  popup.style.left = `${left}px`;
  popup.style.top = `${top}px`;
  const fromRight = x - left > width / 2;
  popup.style.transformOrigin = `${downwards ? "top" : "bottom"} ${fromRight ? "right" : "left"}`;
  popup.dataset.opens = downwards ? "down" : "up";
}

function menuItems(own: HTMLElement): HTMLElement[] {
  return [...own.querySelectorAll<HTMLElement>(MENU_ITEM)];
}

// Moves the keyboard among the items of a menu, or the rows of a choice in a dialog: ↑ and ↓ to
// the one before and after, round the ends, Home and End to the first and last.
export function movedAmong(event: KeyboardEvent<HTMLElement>, items: HTMLElement[]): boolean {
  const at = items.indexOf(document.activeElement as HTMLElement);
  const steps: Record<string, number | undefined> = {
    ArrowDown: at + 1,
    ArrowUp: at - 1,
    Home: 0,
    End: items.length - 1,
  };
  const step = steps[event.key];
  if (step === undefined || items.length === 0) {
    return false;
  }
  items[(step + items.length) % items.length]?.focus();
  return true;
}

function drawn(element: HTMLElement): boolean {
  return element.getClientRects().length > 0;
}

// Moves the keyboard in a dialog, by Tab and Shift+Tab, to the part after or before the one it
// is on, round the ends, so that it stays in the dialog until the dialog is left. A part the
// dialog does not draw, as a press an action sheet says in its own way, is passed over.
export function tabbedInDialog(event: KeyboardEvent<HTMLElement>, own: HTMLElement): void {
  const parts = [...own.querySelectorAll<HTMLElement>(TABBABLE)].filter(drawn);
  const at = parts.indexOf(document.activeElement as HTMLElement);
  const step = event.shiftKey ? -1 : 1;
  const next = at < 0 ? (event.shiftKey ? parts.length - 1 : 0) : at + step;
  parts[(next + parts.length) % parts.length]?.focus();
}

// The controls that opened the popups there are.
const openers = new WeakMap<Element, HTMLElement>();

// Whether the part of the app a popup is opened in is in sight: a space, or its part of the
// sidebar, is out of sight while another space or the settings page is on show.
export const InSight = createContext(true);

// Calls close as the part of the app it is drawn in goes out of sight, as when another space comes
// on show by the switch, Back, Forward or a link followed from the keyboard: a popup or a question
// asked in place of a press is out of reach there, and goes. Tells whether the part is in sight.
export function useClosedOutOfSight(close: () => void): boolean {
  const inSight = useContext(InSight);
  useEffect(() => {
    if (!inSight) {
      close();
    }
  }, [inSight]);
  return inSight;
}

// The control that opened the popup an element stands in, or, where it stands in none, the element.
export function openedFrom(element: Element | null): Element | null {
  const popup = element?.closest(".popup");
  return (popup && openers.get(popup)) ?? element;
}

// Tells of every press in the window, one in a frame among them, until what is returned is called.
export function onPresses(pressed: (target: EventTarget | null) => void): () => void {
  const told = (event: Event) => pressed(event.target);
  const heard = hearingAll();
  heard.forEach((each) => each.addEventListener("pointerdown", told, true));
  return () => heard.forEach((each) => each.removeEventListener("pointerdown", told, true));
}

// A popup a control opens under itself and closes again by another press: what the control takes as
// its own, where the popup opens, while it is open, and what leaves it, with the keyboard back to
// the control or not.
export function useToggled(edge: Opening["edge"]): {
  control: { "aria-expanded": boolean; onClick: (event: MouseEvent<HTMLElement>) => void };
  opening: Opening | undefined;
  leave: (refocus: boolean) => void;
} {
  const [opening, setOpening] = useState<Opening>();
  function leave(refocus: boolean) {
    setOpening(undefined);
    if (refocus) {
      opening?.opener.focus();
    }
  }
  return {
    control: {
      "aria-expanded": opening !== undefined,
      onClick: ({ currentTarget }) =>
        opening === undefined ? setOpening(togglingAt(currentTarget, edge)) : leave(true),
    },
    opening,
    leave,
  };
}

// How many action sheets stand: one that takes the place of another, as a question takes that of
// the menu it was asked from, rises over a page dimmed already.
let sheetsStanding = 0;

// A popup over the page, beside what opened it: a menu; a question asked before a press is sent;
// or, as a dialog that asks nothing, settings, which are laid out as a menu is. The keyboard goes
// to its first item, or to the button marked autoFocus, or stays in the field that took it. Escape
// leaves it for the control that opened it, and so does Tab a menu; in a dialog, Tab and Shift+Tab
// go round its parts. A press outside it leaves it where the press was.
//
// In one column it is an action sheet instead, which rises from the window's foot over the page
// dimmed, the bar of tabs a phone has at its foot included: what it holds in one rounded group,
// under its name, or a menu's own heading, and 取消 in a block of its own below the group (menu.css).
// A press on 取消 or on the page dimmed leaves it, as Escape does, for the control that opened it;
// the dimmed page takes every press while it stands, and the keyboard goes round its parts as in a
// popup. A question's own press that declines it gives way to 取消 there, and the presses that answer
// it are not heard for a moment after it rises, from the finger or the keyboard alike, so that a
// press made twice does not answer it unread; 取消, the dimmed page and a field are heard at once.
// Opened in one column, it stays an action sheet while the window changes its size and stays one
// column.
export function Popup({
  opening,
  role,
  label,
  asks = role === "dialog",
  dismissLabel,
  onLeave,
  children,
}: {
  opening: Opening;
  role: "menu" | "dialog";
  label: string;
  asks?: boolean;
  // After a request has been sent, leaving the sheet may no longer cancel it.
  dismissLabel?: string;
  // Back to the opener, or not, where the reader pressed somewhere else.
  onLeave: (refocus: boolean) => void;
  children: ReactNode;
}) {
  const say = useWords();
  const own = useRef<HTMLDivElement>(null);
  const [rises] = useState(isOneColumn);
  const [follows] = useState(() => rises && sheetsStanding > 0);
  const [answerable, setAnswerable] = useState(!(rises && asks));
  useEffect(() => {
    if (answerable) {
      return undefined;
    }
    const waiting = setTimeout(() => setAnswerable(true), UNHEARD_MS);
    return () => clearTimeout(waiting);
  }, []);
  // A popup stands over the page, outside the part it was opened in, and would stay there, with
  // the keyboard, over the space shown after Back or a link followed from the keyboard, though
  // nothing of the space it came from is to be reached: it goes as its part goes out of sight, in
  // the same drawing, and is left, as by a press elsewhere.
  const inSight = useClosedOutOfSight(() => onLeave(false));

  useLayoutEffect(() => {
    if (own.current !== null && !rises) {
      place(own.current, opening);
    }
  }, [opening]);

  useEffect(() => {
    const element = own.current;
    if (element === null) {
      return undefined;
    }
    openers.set(element, opening.opener);
    // A part that took the keyboard as it opened, as a field, keeps it. An action sheet's question
    // gives it to 取消 where it marks none of its own presses for it.
    if (!element.contains(document.activeElement)) {
      const first =
        [...element.querySelectorAll<HTMLElement>("[data-autofocus]")].find(drawn) ??
        menuItems(element)[0] ??
        (rises && asks ? element.querySelector<HTMLElement>(".action-cancel") : null) ??
        [...element.querySelectorAll<HTMLElement>(TABBABLE)].find(drawn) ??
        element;
      first.focus({ preventScroll: true });
    }
    const heardNoMore = onPresses((target) => {
      const within =
        target instanceof Node &&
        (element.contains(target) || (opening.toggled && opening.opener.contains(target)));
      if (!within) {
        onLeave(false);
      }
    });
    // A window that changes its size moves the opener away from where the popup stands, and one
    // that takes the wide layout leaves an action sheet out of place.
    const resized = () => {
      if (!rises || !isOneColumn()) {
        onLeave(false);
      }
    };
    addEventListener("resize", resized);
    if (rises) {
      sheetsStanding += 1;
    }
    return () => {
      heardNoMore();
      removeEventListener("resize", resized);
      if (rises) {
        sheetsStanding -= 1;
      }
    };
  }, []);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape" || (event.key === "Tab" && role === "menu")) {
      event.preventDefault();
      event.stopPropagation();
      onLeave(true);
      return;
    }
    if (event.key === "Tab" && own.current !== null) {
      event.preventDefault();
      event.stopPropagation();
      tabbedInDialog(event, own.current);
      return;
    }
    const inField = event.target instanceof HTMLInputElement;
    // Space presses an item that is a link, as it presses the others, which are buttons.
    if (role === "menu" && event.key === " " && event.target instanceof HTMLAnchorElement) {
      event.preventDefault();
      event.target.click();
    }
    if (
      role === "menu" &&
      !inField &&
      own.current !== null &&
      movedAmong(event, menuItems(own.current))
    ) {
      event.preventDefault();
    }
  }

  if (!inSight) {
    return null;
  }
  const kind = asks ? "popup question" : "popup menu";
  return createPortal(
    <div
      ref={own}
      className={rises ? `${kind} action-sheet` : kind}
      role={role}
      aria-label={label}
      aria-modal={role === "dialog" ? true : undefined}
      tabIndex={-1}
      data-follows={follows || undefined}
      onKeyDown={onKeyDown}
    >
      {rises ? (
        <>
          <div className="action-scrim" aria-hidden="true" onClick={() => onLeave(true)} />
          <div className="action-body">
            <div
              className="action-group"
              data-unheard={answerable ? undefined : ""}
              onClickCapture={(event) => {
                if (
                  !answerable &&
                  event.target instanceof Element &&
                  event.target.closest(ANSWERS) !== null
                ) {
                  event.preventDefault();
                  event.stopPropagation();
                }
              }}
            >
              <p className="action-title" aria-hidden="true">
                {label}
              </p>
              {children}
            </div>
            <div className="action-end">
              <button
                type="button"
                className="action-cancel"
                role={role === "menu" ? "menuitem" : undefined}
                tabIndex={role === "menu" ? -1 : undefined}
                onClick={() => onLeave(true)}
              >
                {dismissLabel ?? say(CANCEL)}
              </button>
            </div>
          </div>
        </>
      ) : (
        children
      )}
    </div>,
    document.body,
  );
}

// A question asked before an act that cannot be undone, which in one column, where it is not asked
// in the place of the press that asks it, rises as an action sheet over that press, which stays
// where it is (Popup). It says what the caller gives it, the presses that answer it but 取消
// among them; a question whose press is not drawn is left at once.
export function RisenQuestion({
  opener,
  label,
  onLeave,
  children,
}: {
  opener: RefObject<HTMLElement | null>;
  label: string;
  onLeave: (refocus: boolean) => void;
  children: ReactNode;
}) {
  const [opening, setOpening] = useState<Opening>();
  useLayoutEffect(() => {
    if (opener.current === null) {
      onLeave(false);
    } else {
      setOpening(openingAt(opener.current));
    }
  }, []);
  return opening === undefined ? null : (
    <Popup opening={opening} role="dialog" label={label} onLeave={onLeave}>
      {children}
    </Popup>
  );
}

// An item of a menu, which the keyboard reaches by the arrows, not by Tab.
export function MenuItem({
  onChoose,
  checked,
  disabled,
  focusOnOpen,
  children,
}: {
  onChoose: () => void;
  checked?: boolean;
  disabled?: boolean;
  focusOnOpen?: boolean;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      role={checked === undefined ? "menuitem" : "menuitemradio"}
      aria-checked={checked}
      aria-disabled={disabled}
      tabIndex={-1}
      data-autofocus={focusOnOpen && !disabled ? "" : undefined}
      onClick={() => !disabled && onChoose()}
    >
      {children}
    </button>
  );
}

// Opens a menu from the keyboard as the context menu key and Shift+F10 do, the second as
// browsers that give no contextmenu event for it.
export function isMenuKey(event: KeyboardEvent): boolean {
  return event.key === "ContextMenu" || (event.key === "F10" && event.shiftKey);
}
