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
    const show = () => {
      clearTimeout(timer);
      setOpen(true);
    };
    const leave = () => {
      clearTimeout(timer);
      if (!over && !dragging) {
        timer = setTimeout(() => {
          if (!holdsKeyboard(column)) {
            setOpen(false);
          }
        }, CLOSE_MS);
      }
    };
    const arrive = (event: PointerEvent) => {
      if (over || event.pointerType !== "mouse" || event.buttons) {
        return;
      }
      // While the column slides shut, crossing the part still on screen should
      // not reopen it. Only the strip at the edge starts another preview.
      if (
        !column.hasAttribute("data-preview") &&
        !(event.target instanceof Node && edge.contains(event.target))
      ) {
        return;
      }
      over = true;
      inFrames.dispatchEvent(new Event(WATCH_FRAME_POINTER));
      clearTimeout(timer);
      timer = setTimeout(show, OPEN_MS);
    };
    const away = () => {
      over = false;
      leave();
    };
    const press = () => {
      dragging = true;
      clearTimeout(timer);
    };
    const letGo = () => {
      if (dragging) {
        dragging = false;
        leave();
      }
    };
    const focus = () => {
      if (edge.matches(":focus-visible")) {
        show();
      }
    };
    const blur = (event: FocusEvent) => {
      if (event.target instanceof Element && column.contains(openedFrom(event.target))) {
        leave();
      }
    };
    const dismiss = () => {
      clearTimeout(timer);
      setOpen(false);
    };
    const keyed = (event: KeyboardEvent) => {
      if (
        dismissesPreview(event) &&
        column.hasAttribute("data-preview") &&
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
    column.addEventListener("pointerleave", away, { signal });
    inFrames.addEventListener(
      "pointerenter",
      () => {
        dragging = false;
        away();
      },
      { signal },
    );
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
    const stopPresses = onPresses(() => {
      if (!over && column.hasAttribute("data-preview")) {
        leave();
      }
    });
    return () => {
      stopPresses();
      hearing.abort();
      clearTimeout(timer);
    };
  }, [own, enabled]);
  return enabled && open;
}
