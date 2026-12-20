import { useLayoutEffect, useState, type RefObject } from "react";
import { dismissesPreview, inFrames, WATCH_FRAME_POINTER } from "./hearing";
import { onPresses, openedFrom } from "./menu";

// A pointer on its way past the edge need not open the column. A short excursion outside
// the preview, as on the way to a menu, should not put it away either.
const OPEN_MS = 180;
const CLOSE_MS = 260;

function holdsKeyboard(column: HTMLElement): boolean {
  const active = document.activeElement;
  if (!active || !column.contains(openedFrom(active))) {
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
    if (!enabled || !column || !edge) {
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
          if (!holdsKeyboard(column)) {
            setOpen(false);
          }
        }, CLOSE_MS);
      }
    };

    // A drag cannot open the preview. Once open, follow the mouse across the
    // whole column, even on the way back during a drag.
    const canOpen = ({ buttons, target }: PointerEvent) =>
      !buttons && target instanceof Node && edge.contains(target);
    const arrive = (event: PointerEvent) => {
      if (over || event.pointerType !== "mouse") {
        return;
      }
      if (previewing()) {
        clearTimeout(timer);
      } else if (canOpen(event)) {
        timer = setTimeout(() => setOpen(true), OPEN_MS);
      } else {
        return;
      }
      over = true;
      inFrames.dispatchEvent(new Event(WATCH_FRAME_POINTER));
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

    const focus = () => {
      if (edge.matches(":focus-visible")) {
        clearTimeout(timer);
        setOpen(true);
      }
    };
    const blur = (event: FocusEvent) => {
      if (event.target instanceof Element && column.contains(openedFrom(event.target))) {
        closeSoon();
      }
    };
    const keyed = (event: KeyboardEvent) => {
      if (
        dismissesPreview(event) &&
        previewing() &&
        !(event.target instanceof Element && event.target.closest(".popup, .confirm"))
      ) {
        event.preventDefault();
        dismiss();
      }
    };

    // Chrome can deliver the crossing only to the kept page. On the way back the
    // column may see a move without an enter, even when the pointer is on its edge.
    edge.addEventListener("pointerenter", arrive, { signal });
    // When a popup closes over the column, the mouse re-enters without moving.
    column.addEventListener("pointerenter", arrive, { signal });
    column.addEventListener("pointermove", arrive, { signal });
    column.addEventListener("pointerleave", leave, { signal });
    inFrames.addEventListener("pointerenter", returnedToPage, { signal });
    inFrames.addEventListener("dismisspreview", dismiss, { signal });
    column.addEventListener("pointerdown", press, { signal });
    document.addEventListener("pointerup", letGo, { signal });
    document.addEventListener("pointercancel", letGo, { signal });
    window.addEventListener("blur", letGo, { signal });
    edge.addEventListener("focus", focus, { signal });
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
