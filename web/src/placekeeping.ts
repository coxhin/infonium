import { useLayoutEffect } from "react";
import { hearingAll, READER_INPUT } from "./hearing";
import { READER } from "./scrolling";
import type { Standing } from "./standing";

// The place the reader reads at, kept while the column beside the reader folds or unfolds: what is
// read changes its width at every frame of that and its lines break elsewhere, but the line at the
// top of what is shown stays the line at the top.

// How long the place is kept, in milliseconds: longer than the column takes to fold, and than a
// view takes to lay itself out anew once it has.
const KEPT_FOR = 1000;

// Where the reader stands in the view on show, as the view tells it: at once, or, where another
// must be asked, as the agent of a kept page, once it has answered.
type Told = Standing | undefined | Promise<Standing | undefined>;

// How the view on show tells where the reader stands in it.
let tell: (() => Told) | undefined;
// Where the reader was last kept in that view.
let kept: Standing | undefined;
// Ends the keeping under way.
let keeping = new AbortController();
// Makes at once the change that waits for where the reader stands, if one does.
let waiting: (() => void) | undefined;

// A view tells, while it is on show, where the reader stands in it.
export function useStandingTold(onShow: boolean, stand: () => Told): void {
  useLayoutEffect(() => {
    if (onShow) {
      tell = stand;
    }
  });
  useLayoutEffect(() => {
    if (!onShow) {
      return undefined;
    }
    return () => {
      waiting?.();
      keeping.abort();
      tell = undefined;
      kept = undefined;
    };
  }, [onShow]);
}

// Makes a change that changes the reader's width, and keeps the reader's place until it is over,
// they move or point elsewhere, as at a citation, whose passage is then theirs to see, or another
// view comes on show. A reader who has not moved since their place was last
// kept is kept at that very place, so that a column folded and unfolded leaves the text where it was.
// Where the view must ask where the reader stands, the change waits for the answer; a change
// asked for meanwhile makes it at once, without keeping the place, so that changes are made in
// their order.
export function keepingStanding(change: () => void): void {
  waiting?.();
  keeping.abort();
  const told = kept?.holds() ? kept : tell?.();
  if (!(told instanceof Promise)) {
    keep(told, change);
    return;
  }
  let made = false;
  const make = (standing: Standing | undefined) => {
    if (!made) {
      made = true;
      waiting = undefined;
      keep(standing, change);
    }
  };
  waiting = () => make(undefined);
  void told.then(make);
}

function keep(standing: Standing | undefined, change: () => void): void {
  kept = standing;
  change();
  const reader = document.querySelector(READER);
  if (standing === undefined || reader === null) {
    return;
  }
  const own = new AbortController();
  keeping = own;
  const { signal } = own;
  const over = () => own.abort();
  // Safari lays a kept page out after the frame it stands in, so the reader is put back once more.
  const resized = new ResizeObserver(() => {
    standing.putBack();
    requestAnimationFrame(() => signal.aborted || standing.putBack());
  });
  [reader, ...reader.children].forEach((element) => resized.observe(element));
  signal.addEventListener("abort", () => {
    resized.disconnect();
    standing.over?.();
  });
  const heard = { capture: true, passive: true, signal };
  hearingAll().forEach((target) =>
    READER_INPUT.forEach((kind) => target.addEventListener(kind, over, heard)),
  );
  setTimeout(over, KEPT_FOR);
}
