import { useLayoutEffect, useRef } from "react";

// The place the reader reads at, kept while the column beside the reader folds or unfolds: what is
// read changes its width at every frame of that and its lines break elsewhere, but the line at the
// top of what is shown stays the line at the top.

// Where the reader stands in a view: what puts them back there, and whether they stand there still.
export type Standing = { putBack: () => void; holds: () => boolean };

// What the reader does to move in what they read: after it, the place is theirs.
const READER_INPUT = ["wheel", "touchmove", "keydown"];
// How long the place is kept, in milliseconds: longer than the column takes to fold, and than a
// view takes to lay itself out anew once it has.
const KEPT_FOR = 1000;
// A place nearer than this many pixels to where it was left is the same place.
const SAME = 1;
// A line of which no more than this many pixels are shown is not the line at the top.
const SLIVER = 4;

// The first letter in the element, in its order, that is shown below a height of the window.
function letterBelow(element: Element, height: number): Range | undefined {
  if (element.getBoundingClientRect().bottom <= height + SLIVER) {
    return undefined;
  }
  for (const child of element.childNodes) {
    if (child.nodeType === Node.ELEMENT_NODE) {
      const letter = letterBelow(child as Element, height);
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
// letter it begins with, which what scrolls puts back where it stood in the window. A letter that
// has left the page, as one of a block drawn anew, is put back nowhere.
export function standingInText(
  element: Element,
  height: number,
  scroller: Element | Window,
): Standing | undefined {
  const letter = letterBelow(element, height);
  if (letter === undefined) {
    return undefined;
  }
  const { top } = letter.getBoundingClientRect();
  const moved = () => {
    const place = letter.getBoundingClientRect();
    return place.height > 0 ? place.top - top : undefined;
  };
  return {
    putBack: () => scroller.scrollBy({ top: moved() ?? 0, behavior: "instant" }),
    holds: () => Math.abs(moved() ?? SAME) < SAME,
  };
}

type Tell = () => Standing | undefined;
// How the view on show tells where the reader stands in it.
let tell: Tell | undefined;
// Where the reader was last kept, by the view that told it.
let kept: { by: Tell; standing: Standing } | undefined;
let release: (() => void) | undefined;

// A view tells, while it is on show, where the reader stands in it.
export function useStandingTold(onShow: boolean, stand: Tell): void {
  const latest = useRef(stand);
  useLayoutEffect(() => {
    latest.current = stand;
  });
  useLayoutEffect(() => {
    if (!onShow) {
      return undefined;
    }
    const told = () => latest.current();
    tell = told;
    return () => {
      tell = tell === told ? undefined : tell;
      kept = kept?.by === told ? undefined : kept;
    };
  }, [onShow]);
}

// Makes a change that changes the reader's width, and keeps the reader's place until it is over or
// they move. A reader who has not moved since their place was last kept is kept at that very place,
// so that a column folded and unfolded leaves the text where it was.
export function keepingPlace(change: () => void): void {
  release?.();
  const by = tell;
  const standing = kept !== undefined && kept.by === by && kept.standing.holds() ? kept.standing : by?.();
  kept = by === undefined || standing === undefined ? undefined : { by, standing };
  change();
  const reader = document.querySelector("main");
  if (standing === undefined || reader === null) {
    return;
  }
  const resized = new ResizeObserver(standing.putBack);
  [reader, ...reader.children].forEach((element) => resized.observe(element));
  const done = () => {
    resized.disconnect();
    clearTimeout(timer);
    READER_INPUT.forEach((kind) => removeEventListener(kind, done, true));
    release = undefined;
  };
  const timer = setTimeout(done, KEPT_FOR);
  READER_INPUT.forEach((kind) => addEventListener(kind, done, { capture: true, passive: true }));
  release = done;
}
