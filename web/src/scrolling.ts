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

// The line, in the coordinates of the window, below which a scroller around the element, its
// nearest unless another is given, shows it uncovered: the top of what the scroller shows, or the
// bottom of a sticky element before the element that covers that top, as the head of the reader
// does.
export function uncoveredTop(element: Element, scroller = scrollerOf(element)): number {
  let top = shownBy(scroller).top;
  for (let inner: Element | null = element; inner !== null && inner !== scroller; ) {
    for (let before = inner.previousElementSibling; before !== null; ) {
      const place = before.getBoundingClientRect();
      if (place.top <= top + 1 && place.bottom > top && isSticky(before)) {
        top = place.bottom;
      }
      before = before.previousElementSibling;
    }
    inner = inner.parentElement;
  }
  return top;
}

// The line above which the scroller shows the element uncovered: the foot of what the scroller
// shows, or the top of a sticky element after the element that is held there, as the reader's
// status line is, or, in one column, the column beside the reader, open or folded to its bar.
export function uncoveredFoot(element: Element, scroller = scrollerOf(element)): number {
  let foot = shownBy(scroller).bottom;
  for (let inner: Element | null = element; inner !== null && inner !== scroller; ) {
    for (let after = inner.nextElementSibling; after !== null; ) {
      const place = after.getBoundingClientRect();
      if (place.bottom >= foot - 1 && place.top < foot && isSticky(after)) {
        foot = place.top;
      }
      after = after.nextElementSibling;
    }
    inner = inner.parentElement;
  }
  return foot;
}

export function inView(element: Element): boolean {
  const view = viewOf(element);
  const place = element.getBoundingClientRect();
  return place.bottom > view.top && place.top < view.bottom;
}
