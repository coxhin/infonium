// Where the reader stands in a text, by the letter at the top of what is shown, and what puts them
// back there: in the reader's own views, while the column beside the reader folds or unfolds
// (placekeeping.ts), and in a kept page, by its agent, which the reader cannot reach into.

// Where the reader stands in a view: what puts them back there, whether they stand there still,
// and, where another keeps the place, as the agent of a kept page does, what tells it that the
// keeping is over.
export type Standing = { putBack: () => void; holds: () => boolean; over?: () => void };

// A place nearer than this many pixels to where it was left is the same place.
const SAME = 1;
// A line of which no more than this many pixels are shown is not the line at the top.
const SLIVER = 4;

// The edges, in the coordinates of its window, of what an element is held in when it is sticky: the
// nearest element around it that is made to scroll, or the window, which a page's root and body
// scroll.
function edgesHeldIn(element: Element): { top: number; bottom: number } {
  const page = element.ownerDocument;
  for (
    let around = element.parentElement;
    around !== null && around !== page.body && around !== page.documentElement;
    around = around.parentElement
  ) {
    const { overflowY } = getComputedStyle(around);
    if (overflowY !== "visible" && overflowY !== "clip") {
      const top = around.getBoundingClientRect().top + around.clientTop;
      return { top, bottom: top + around.clientHeight };
    }
  }
  return {
    top: 0,
    bottom: page.scrollingElement?.clientHeight ?? page.defaultView?.innerHeight ?? 0,
  };
}

// Whether the element is held where it stands while what is around it scrolls on, as the menu or a
// heading of a web page kept as it was often is: it is fixed, or it is sticky by an edge and either
// stands at that edge now or is no taller than what it is held in, which brings it there as soon as
// it reaches it, as a change of width may do. A sticky element taller than that, as a column that
// holds a text, scrolls with the rest until it stands at its edge; one held by no edge always does.
// The root of a page is held by nothing.
function isHeld(element: Element): boolean {
  if (element === element.ownerDocument.documentElement) {
    return false;
  }
  const { position, top, bottom } = getComputedStyle(element);
  if (position === "fixed") {
    return true;
  }
  if (
    (position !== "sticky" && position !== "-webkit-sticky") ||
    (top === "auto" && bottom === "auto")
  ) {
    return false;
  }
  const place = element.getBoundingClientRect();
  const edges = edgesHeldIn(element);
  return (
    place.height <= edges.bottom - edges.top ||
    Math.abs(place.top - (edges.top + parseFloat(top))) < SAME ||
    Math.abs(place.bottom - (edges.bottom - parseFloat(bottom))) < SAME
  );
}

// Whether the element, or one around it, is held to what scrolls: it stays where it is while the
// text scrolls under it, and no line of it tells where the reader stands.
export function standsHeld(element: Element): boolean {
  return isHeld(element) || (element.parentElement !== null && standsHeld(element.parentElement));
}

function reachesBelow(element: Element, height: number): boolean {
  return element.getBoundingClientRect().bottom > height + SLIVER;
}

// The first letter in the element, in its order, that is shown below a height of the window and
// is not held there.
function letterBelow(element: Element, height: number): Range | undefined {
  for (const child of element.childNodes) {
    if (child.nodeType === Node.ELEMENT_NODE) {
      const inner = child as Element;
      const letter =
        reachesBelow(inner, height) && !isHeld(inner) ? letterBelow(inner, height) : undefined;
      if (letter !== undefined) {
        return letter;
      }
    } else if (child.nodeType === Node.TEXT_NODE) {
      const text = child as Text;
      const range = text.ownerDocument.createRange();
      // Whether the text up to a letter reaches below the height.
      const reaches = (from: number, letter: number) => {
        range.setStart(text, from);
        range.setEnd(text, letter + 1);
        return range.getBoundingClientRect().bottom > height + SLIVER;
      };
      let first = 0;
      let last = text.length - 1;
      if (last >= 0 && reaches(first, last)) {
        while (first < last) {
          const middle = Math.floor((first + last) / 2);
          if (reaches(first, middle)) {
            last = middle;
          } else {
            first = middle + 1;
          }
        }
        reaches(first, first);
        return range;
      }
    }
  }
  return undefined;
}

// Where the reader stands in the text of the element: at the line at a height of the window, by the
// letter it begins with, which what scrolls puts back where it stood in the window, or as near as
// the text reaches: near its end a wider text ends sooner. The reader still stands there as long as
// the letter is where it was last put, and what scrolls where it was left: a letter held where it
// stands, as one of a page's menu that nothing else told, stays where it was put while the reader
// reads on. One that has left the page, as a letter of a block drawn anew has, or that has come to
// be held, is put back nowhere.
export function standingInText(
  element: Element,
  height: number,
  scroller: Element | Window,
): Standing | undefined {
  const letter = reachesBelow(element, height) ? letterBelow(element, height) : undefined;
  const around = letter?.startContainer.parentElement ?? undefined;
  if (letter === undefined || around === undefined) {
    return undefined;
  }
  const { top } = letter.getBoundingClientRect();
  // How far the letter is from where it stood.
  const moved = () => {
    const place = letter.getBoundingClientRect();
    return place.height > 0 && !standsHeld(around) ? place.top - top : undefined;
  };
  const scrolledTo = () => ("scrollY" in scroller ? scroller.scrollY : scroller.scrollTop);
  // How far from there it was last put, and where what scrolls was left then.
  let left: number | undefined = 0;
  let at = scrolledTo();
  return {
    putBack: () => {
      scroller.scrollBy({ top: moved() ?? 0, behavior: "instant" });
      left = moved();
      at = scrolledTo();
    },
    holds: () => {
      const now = moved();
      return (
        now !== undefined &&
        left !== undefined &&
        Math.abs(now - left) < SAME &&
        Math.abs(scrolledTo() - at) < SAME
      );
    },
  };
}
