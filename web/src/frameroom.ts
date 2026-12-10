import { useLayoutEffect, useState, type RefObject } from "react";
import type { Room } from "./pagemessages";
import { measureAgainstFoot, READER, scrollerOf, scrolls, uncovered, viewOf } from "./scrolling";

// Where the frame of a kept page stands in the reader's window: how tall it is, the room the window
// shows of it, which the page's agent brings a passage into (pageagent/pageroom.ts), and the reader
// brought to the top of the window where that scrolls.

// A frame never shorter than this, in pixels, however little of the window is left for it:
// enough for a few lines of a page. A phone in one column, 390 by 844 pixels with the column
// beside the reader open, leaves 316.
const SHORTEST_FRAME = 160;
// A part of the frame in view smaller than this, in pixels, less than a line, is no room to show a
// passage in; the whole frame is taken instead.
const LEAST_ROOM = 20;

// The part of the frame, in the frame's own coordinates, that the window shows the reader: not
// what lies above the reader's top or under what is held at the foot of the reader or the window.
export function roomInFrame(frame: HTMLIFrameElement): Room {
  const top = frame.getBoundingClientRect().top + frame.clientTop;
  const room = {
    top: Math.max(top, viewOf(frame).top) - top,
    bottom: Math.min(top + frame.clientHeight, uncovered(frame).foot) - top,
  };
  return room.bottom - room.top < LEAST_ROOM ? { top: 0, bottom: frame.clientHeight } : room;
}

// Where the window itself scrolls, as in one column, brings the reader to the top of the
// window, where the frame stands whole below the reader's head.
export function bringReaderToTop(frame: HTMLIFrameElement): void {
  const reader = frame.closest(READER);
  if (reader !== null && scrollerOf(frame) === null) {
    scrollBy({ top: reader.getBoundingClientRect().top, behavior: "instant" });
  }
}

// The frame, its border included, as tall as what the reader has of the window below what stands
// above the frame in the reader, and above what is held at the foot: the reader's status line, or
// the column held at the foot of the window; measured again whenever any of it changes size, as
// when that column is folded, and whenever something in the reader comes or goes, as a note over
// the frame or, where the window takes another layout, the status line under it; and, where that
// column is a sheet, the moment it is told to go to another height (scrolling.ts).
export function useFrameHeight(
  frame: RefObject<HTMLIFrameElement | null>,
  onShow: boolean,
): number | undefined {
  const [height, setHeight] = useState<number>();
  useLayoutEffect(() => {
    const element = frame.current;
    const reader = element?.closest(READER) ?? null;
    if (!onShow || element === null || reader === null) {
      return;
    }
    function measure() {
      if (element === null || reader === null) {
        return;
      }
      const scrolled = scrolls(getComputedStyle(reader).overflowY);
      const above =
        element.getBoundingClientRect().top -
        reader.getBoundingClientRect().top +
        (scrolled ? reader.scrollTop : 0);
      const view = uncovered(element).foot - viewOf(element).top;
      setHeight(Math.max(SHORTEST_FRAME, Math.floor(view - above)));
    }
    measure();
    const resized = new ResizeObserver(measure);
    // What is observed anew is measured anew.
    const observe = () =>
      [document.documentElement, reader, ...reader.children].forEach((part) =>
        resized.observe(part),
      );
    observe();
    const changed = new MutationObserver(observe);
    changed.observe(reader, { childList: true });
    addEventListener("resize", measure);
    const settledFoot = measureAgainstFoot(measure);
    return () => {
      resized.disconnect();
      changed.disconnect();
      removeEventListener("resize", measure);
      settledFoot();
    };
  }, [frame, onShow]);
  return height;
}
