import { useLayoutEffect, useState, type RefObject } from "react";
import { dismissesPreview, inFrames, WATCH_FRAME_POINTER } from "./hearing";
import { onPresses, openedFrom } from "./menu";

// A pointer on its way past the edge, or to a press on it, need not open the column. A short
// excursion outside the preview, as on the way to a menu, should not put it away either.
const OPEN_MS = 250;
const CLOSE_MS = 260;

// Whether the keyboard is in use in the tools the preview shows, which holds them open. On the edge
// it is not: Enter or Escape may have left it there long before the mouse comes by.
function holdsKeyboard(tools: Element): boolean {
  const active = document.activeElement;
  if (!active || !tools.contains(openedFrom(active))) {
    return false;
  }
  // A popup lives outside the column. A button clicked with the mouse can still hold
  // focus after the pointer leaves, without the reader using the keyboard in it.
  return (
    active.closest(".popup") !== null ||
    active.matches(":focus-visible, input, textarea, select, [contenteditable]")
  );
}

// The preview borrows the folded column, with its current tab, scroll and drafts. Only
// pinning it changes the reader's width or the choice the browser remembers.
export function useSidePreview(own: RefObject<HTMLElement | null>, enabled: boolean): boolean {
  const [open, setOpen] = useState(false);
  useLayoutEffect(() => {
    const column = own.current;
    const edge = column?.querySelector<HTMLButtonElement>(".side-edge");
    const tools = column?.querySelector(".side-in");
    if (!enabled || !column || !edge || !tools) {
      setOpen(false);
      return;
    }

    const hearing = new AbortController();
    const { signal } = hearing;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let over = false;
    let dragging = false;
    const previewing = () => column.hasAttribute("data-preview");

    const dismiss = () => {
      clearTimeout(timer);
      setOpen(false);
    };
    const closeSoon = () => {
      if (over || dragging) {
        return;
      }
      clearTimeout(timer);
      if (previewing()) {
        timer = setTimeout(() => {
          if (!holdsKeyboard(tools)) {
            setOpen(false);
          }
        }, CLOSE_MS);
      }
    };

    // A drag cannot open the preview. Once open, follow the mouse across the
    // whole column, even on the way back during a drag.
    const canOpen = ({ buttons, target }: PointerEvent) =>
      !buttons && target instanceof Node && edge.contains(target);
    const stayOver = () => {
      over = true;
      inFrames.dispatchEvent(new Event(WATCH_FRAME_POINTER));
    };
    const arrive = (event: PointerEvent) => {
      if (event.pointerType !== "mouse" || (!previewing() && !canOpen(event))) {
        return;
      }
      clearTimeout(timer);
      if (!previewing()) {
        timer = setTimeout(() => setOpen(true), OPEN_MS);
      }
      stayOver();
    };
    const move = (event: PointerEvent) => {
      if (!over) {
        arrive(event);
      }
    };
    const leave = () => {
      over = false;
      closeSoon();
    };
    const press = () => {
      dragging = true;
      clearTimeout(timer);
    };
    const letGo = () => {
      if (dragging) {
        dragging = false;
        closeSoon();
      }
    };
    const returnedToPage = () => {
      // A kept page reports the mouse there only once the buttons are up.
      dragging = false;
      leave();
    };

    // Open on arrival so the next Tab can reach the tools, even on auto-repeat.
    // Releasing Tab after Escape must leave the preview closed.
    const tabbed = ({ target }: FocusEvent) => {
      if (target === edge) {
        clearTimeout(timer);
        setOpen(true);
      }
    };
    // Watch just the focus move made by this navigation. Tab may leave the document.
    const watchArrival = () => {
      document.addEventListener("focusin", tabbed, { once: true, signal });
      setTimeout(() => document.removeEventListener("focusin", tabbed), 0);
    };
    // Tab out of a kept page sends no keydown here. The window regains focus on
    // the body just before the browser moves it to the next control. Switching
    // back to a window with the edge already focused is not such a move.
    const inPage = () => document.activeElement?.matches("iframe.webpage-frame");
    let fromPage = inPage();
    const leftWindow = () => {
      fromPage = inPage();
      letGo();
    };
    const enteredWindow = () => {
      if (fromPage && document.activeElement === document.body) {
        watchArrival();
      }
      fromPage = false;
    };
    // Gone from the edge into the tools, or back, the keyboard has not left the column.
    const blur = ({ target, relatedTarget }: FocusEvent) => {
      const stays = relatedTarget instanceof Node && column.contains(relatedTarget);
      if (!stays && target instanceof Element && column.contains(openedFrom(target))) {
        closeSoon();
      }
    };
    const keyed = (event: KeyboardEvent) => {
      if (event.key === "Tab" && !event.defaultPrevented) {
        watchArrival();
      }
      if (
        dismissesPreview(event) &&
        previewing() &&
        !(event.target instanceof Element && event.target.closest(".popup, .confirm"))
      ) {
        event.preventDefault();
        dismiss();
      }
    };

    // Folded by a press on its edge, the column has the mouse on it still. It opens on the
    // mouse's next visit, not over the text the reader has just made room for.
    if (column.matches(":hover")) {
      stayOver();
    }

    // Chrome can deliver the crossing only to the kept page. On the way back the
    // column may see a move without an enter, even when the pointer is on its edge.
    edge.addEventListener("pointerenter", arrive, { signal });
    // When a popup closes over the column, the mouse re-enters without moving.
    column.addEventListener("pointerenter", arrive, { signal });
    column.addEventListener("pointermove", move, { signal });
    column.addEventListener("pointerleave", leave, { signal });
    inFrames.addEventListener("pointerenter", returnedToPage, { signal });
    inFrames.addEventListener("dismisspreview", dismiss, { signal });
    column.addEventListener("pointerdown", press, { signal });
    document.addEventListener("pointerup", letGo, { signal });
    document.addEventListener("pointercancel", letGo, { signal });
    window.addEventListener("blur", leftWindow, { signal });
    window.addEventListener("focus", enteredWindow, { signal });
    document.addEventListener("focusout", blur, { signal });
    document.addEventListener("keydown", keyed, { signal });
    // WebKit can remove a popup on an outside press without a focusout. Check
    // again after the press, once the menu has let go of the keyboard.
    const stopPresses = onPresses(closeSoon);
    return () => {
      stopPresses();
      hearing.abort();
      clearTimeout(timer);
    };
  }, [own, enabled]);
  return enabled && open;
}
