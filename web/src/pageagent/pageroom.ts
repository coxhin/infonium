import type { Room } from "../pagemessages";
import { scrolls } from "../scrolling";

// Where the page stands in its frame as infonium changes it: the reader's place kept while the
// page is written anew, and a passage brought into the room the reader's window shows of the
// frame, which the reader tells, and kept there while the page's layout settles.

// An element and where it stands in what the frame shows.
type Place = { element: Element; top: number; height: number };

function placeOf(element: Element): Place {
  const place = element.getBoundingClientRect();
  return { element, top: place.top, height: place.height };
}

// The place to keep while the content of the page's elements that hold blocks changes, which
// moves one only with the elements before it and with its own height: that of the passage
// pointed at, while it is in what the frame shows, and otherwise that of the first of those
// elements, in the page's order, that reaches down into it.
export function placeToKeep(
  page: Document,
  holders: string,
  pointed: Element | null,
): Place | undefined {
  const shown = page.documentElement.clientHeight;
  const place = pointed === null ? undefined : placeOf(pointed);
  const inView = place !== undefined && place.top + place.height > 0 && place.top < shown;
  if (inView && place.height > 0) {
    return place;
  }
  for (const element of page.querySelectorAll(holders)) {
    const held = placeOf(element);
    if (held.height > 0 && held.top + held.height > 0) {
      return held;
    }
  }
  return undefined;
}

// Changes the page and keeps the reader where they were: the element whose place is kept is
// put back where it stood, as large a share of it above the frame's top as before, as near as
// its changed height allows.
export function keepingPlace(before: Place | undefined, view: Window, change: () => void): void {
  change();
  if (before === undefined || !before.element.isConnected) {
    return;
  }
  const share = before.height > 0 ? Math.min(1, Math.max(0, -before.top / before.height)) : 0;
  const after = placeOf(before.element);
  const shift = after.top + share * after.height - (before.top + share * before.height);
  if (Math.abs(shift) >= 1) {
    view.scrollBy({ top: shift, behavior: "instant" });
  }
}

// Puts the passage in the middle of everything in the page that scrolls around it, innermost
// first, and in the page itself in the middle of the room the reader's window shows of the
// frame. A passage larger than the room is put at its start. The jumps are instant, as the
// reader's are.
export function bringIntoView(view: Window, passage: Range, room: Room): void {
  const page = view.document;
  for (
    let ancestor = passage.startContainer.parentElement;
    ancestor !== null;
    ancestor = ancestor.parentElement
  ) {
    const isPage = ancestor === page.scrollingElement;
    const style = view.getComputedStyle(ancestor);
    const place = passage.getBoundingClientRect();
    const shown = isPage
      ? new DOMRect(0, room.top, page.documentElement.clientWidth, room.bottom - room.top)
      : ancestor.getBoundingClientRect();
    if ((isPage || scrolls(style.overflowY)) && ancestor.scrollHeight > ancestor.clientHeight) {
      const margin = Math.max(0, (shown.height - place.height) / 2);
      ancestor.scrollBy({ top: place.top - shown.top - margin, behavior: "instant" });
    }
    if ((isPage || scrolls(style.overflowX)) && ancestor.scrollWidth > ancestor.clientWidth) {
      const margin = Math.max(0, (shown.width - place.width) / 2);
      ancestor.scrollBy({ left: place.left - shown.left - margin, behavior: "instant" });
    }
  }
}

// A scroll position this many pixels from the one infonium left is taken for another's.
const MOVED = 1;

// A passage brought into view is kept in view while the page's layout settles under it: the
// page is parsed before its stylesheets, pictures and fonts arrive, and each of them moves
// what follows it. The passage is brought into view again whenever the page or its frame changes
// its size, something in it loads, or the reader tells of another room, until the reader scrolls,
// presses a key or points anywhere, in the page or in the app around it, or anything else than
// infonium scrolls the page. Where anything else scrolls it, the reader is told that the following
// is over.
export class PassageFollowing {
  private readonly view: Window & typeof globalThis;
  private readonly room: () => Room;
  private readonly ended: () => void;
  private followed: Range | undefined;
  // Where infonium last left the page's scroll.
  private left: number | undefined;
  private pending = 0;

  constructor(view: Window & typeof globalThis, room: () => Room, ended: () => void) {
    this.view = view;
    this.room = room;
    this.ended = ended;
    const page = view.document;
    const resized = new view.ResizeObserver(this.bringAgain);
    resized.observe(page.documentElement);
    if (page.body !== null) {
      resized.observe(page.body);
    }
    view.addEventListener("resize", this.bringAgain);
    page.addEventListener("load", this.bringAgain, true);
    page.fonts.addEventListener("loadingdone", this.bringAgain);
    view.addEventListener("scroll", this.scrolled, { passive: true });
  }

  // Begins to follow a passage, or stops; called right after it is brought into view.
  follow(passage: Range | undefined): void {
    this.followed = passage;
    this.left = this.scrollTop();
  }

  // Puts a passage in the place of the one followed, as when the page's content is written
  // again and its place kept, while one is followed.
  renew(passage: Range): void {
    if (this.followed !== undefined) {
      this.follow(passage);
    }
  }

  // Ends the following, and says whether a passage was followed.
  leave(): boolean {
    const followed = this.followed !== undefined;
    this.followed = undefined;
    return followed;
  }

  readonly bringAgain = (): void => {
    if (this.followed === undefined || this.pending !== 0) {
      return;
    }
    this.pending = requestAnimationFrame(() => {
      this.pending = 0;
      if (this.followed !== undefined) {
        bringIntoView(this.view, this.followed, this.room());
        this.left = this.scrollTop();
      }
    });
  };

  private scrollTop(): number | undefined {
    return this.view.document.scrollingElement?.scrollTop;
  }

  private readonly scrolled = (): void => {
    const top = this.scrollTop();
    if (
      this.followed !== undefined &&
      top !== undefined &&
      this.left !== undefined &&
      Math.abs(top - this.left) > MOVED
    ) {
      this.followed = undefined;
      this.ended();
    }
  };
}
