export function scrolls(overflow: string): boolean {
  return overflow === "auto" || overflow === "scroll";
}

// The nearest element around this one that scrolls its content, or none when the window does.
export function scrollerOf(element: Element): Element | null {
  for (
    let ancestor = element.parentElement;
    ancestor !== null;
    ancestor = ancestor.parentElement
  ) {
    if (scrolls(getComputedStyle(ancestor).overflowY)) {
      return ancestor;
    }
  }
  return null;
}

// What a scroller shows, or the window where none is given, in the coordinates of the window.
function shownBy(scroller: Element | null): DOMRect {
  return scroller?.getBoundingClientRect() ?? new DOMRect(0, 0, innerWidth, innerHeight);
}

// What the element's scroller shows, in the coordinates of the window.
export function viewOf(element: Element): DOMRect {
  return shownBy(scrollerOf(element));
}

function isSticky(element: Element): boolean {
  return getComputedStyle(element).position === "sticky";
}

// Where the top of an element held over the foot of the window stands once it has settled, as the
// sheet's while it changes its height (sheet.tsx), or nothing while it stands nowhere: what is
// measured against it is put where it will be uncovered, not where its top is on the way.
type SettledTop = () => number | undefined;
const heldAtFoot = new WeakMap<Element, SettledTop>();

// Tells that the element is held over the window's foot, and where its top settles; given
// nothing, that it is not.
export function holdAtFoot(element: Element, settled: SettledTop | undefined): void {
  if (settled === undefined) {
    heldAtFoot.delete(element);
  } else {
    heldAtFoot.set(element, settled);
  }
}

// What measures itself against what is held at the window's foot, measured again the moment it is
// told to settle elsewhere: before the page is laid out with the room it leaves under the text, so
// that what fills the window, as the kept page's frame, takes its new size in that same layout, and
// the window keeps its place where the page grows shorter by as much.
const measuredAgainstFoot = new Set<() => void>();

// Measures again whenever what is held at the foot is told to settle elsewhere, until the returned
// function is called.
export function measureAgainstFoot(measure: () => void): () => void {
  measuredAgainstFoot.add(measure);
  return () => measuredAgainstFoot.delete(measure);
}

// Tells that what is held at the window's foot is to settle elsewhere, once its settled top gives
// the new place (holdAtFoot).
export function footSettles(): void {
  measuredAgainstFoot.forEach((measure) => measure());
}

// The two lines, in the coordinates of the window, between which a scroller around the element,
// its nearest unless another is given, shows it uncovered. They are the edges of what the scroller
// shows, or of the sticky elements held at them: one before the element at the top, as the head of
// the reader is, and one after it at the foot, as the reader's status line is. Where the window
// scrolls, as in one column, what is held over its foot covers it too, wherever it stands in the
// page, as the sheet does that the column beside the reader is there, from where its top settles.
export function uncovered(
  element: Element,
  scroller = scrollerOf(element),
): { top: number; foot: number } {
  let { top, bottom: foot } = shownBy(scroller);
  const settledTops: number[] = [];
  const held = (sibling: Element) => {
    const settled = scroller === null ? heldAtFoot.get(sibling)?.() : undefined;
    if (settled !== undefined) {
      settledTops.push(settled);
    }
  };
  for (let inner: Element | null = element; inner !== null && inner !== scroller; ) {
    for (let before = inner.previousElementSibling; before !== null; ) {
      const place = before.getBoundingClientRect();
      if (place.top <= top + 1 && place.bottom > top && isSticky(before)) {
        top = place.bottom;
      }
      held(before);
      before = before.previousElementSibling;
    }
    for (let after = inner.nextElementSibling; after !== null; ) {
      const place = after.getBoundingClientRect();
      if (place.bottom >= foot - 1 && place.top < foot && isSticky(after)) {
        foot = place.top;
      }
      held(after);
      after = after.nextElementSibling;
    }
    inner = inner.parentElement;
  }
  return {
    top,
    foot: settledTops.length === 0 ? foot : Math.max(top, Math.min(foot, ...settledTops)),
  };
}

// The reader: what scrolls in the wide layout, and in one column the window does.
export const READER = "main";
// Sets aside in what scrolls the reader the room that is covered there, wherever the keyboard is,
// or leaves it to the stylesheets again, which set none aside where the keyboard is in what covers
// it (reading.css).
export function setRoomAside(scroller: HTMLElement, aside: boolean): void {
  scroller.style.scrollPaddingBlock = aside
    ? "var(--head-covers, 0px) var(--foot-covers, 0px)"
    : "";
}

// Gives the reader the keyboard, for the keys that scroll to scroll what is read, unless something
// in it holds it. The reader can be focused only as long as it is: a press on the text leaves the
// keyboard with the page itself, as ever.
export function keyboardToReader(): void {
  const reader = document.querySelector<HTMLElement>(READER);
  if (reader === null || reader.contains(document.activeElement)) {
    return;
  }
  reader.tabIndex = -1;
  reader.focus({ preventScroll: true });
  const own = new AbortController();
  reader.addEventListener(
    "blur",
    () => {
      // It keeps the keyboard while the reader is in another window.
      if (document.activeElement !== reader) {
        reader.removeAttribute("tabindex");
        own.abort();
      }
    },
    { signal: own.signal },
  );
}

// Scrolls what is around an element of the reader, if there is one, so that it stands in the middle
// of what the reader shows of it uncovered or, taller than that, at the start of it. The room is set
// aside for this scroll wherever the keyboard is, as on a citation pressed in the column that covers
// the foot.
export function bringToMiddle(
  element: Element | null | undefined,
  behavior?: ScrollBehavior,
): void {
  bringToPosition(element, "center", behavior);
}

export function bringToStart(element: Element | null | undefined): void {
  bringToPosition(element, "start");
}

function bringToPosition(
  element: Element | null | undefined,
  position: "start" | "center",
  behavior?: ScrollBehavior,
): void {
  if (!element) {
    return;
  }
  const reader = element.closest<HTMLElement>(READER);
  const inPane = reader !== null && scrolls(getComputedStyle(reader).overflowY);
  const scroller = inPane ? reader : document.documentElement;
  setRoomAside(scroller, true);
  const { scrollPaddingTop: above, scrollPaddingBottom: below } = getComputedStyle(scroller);
  const room = scroller.clientHeight - parseFloat(above) - parseFloat(below);
  const block = element.getBoundingClientRect().height > room ? "start" : position;
  element.scrollIntoView({ block, behavior });
  setRoomAside(scroller, false);
}

export function inView(element: Element): boolean {
  const view = viewOf(element);
  const place = element.getBoundingClientRect();
  return place.bottom > view.top && place.top < view.bottom;
}
