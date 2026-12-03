import { useEffect, useRef, useSyncExternalStore, type RefObject } from "react";
import { deviceKey } from "./devicekeys";
import { useWords, type Words } from "./words";
import "./zoom.css";

// How large the reader shows a source, apart from the rest of the window: the pages of a PDF by
// their width, the text as a whole. Each keeps its own zoom, which is the reader's, not an
// item's: it stays as it was set when another item is opened, and over a reload of the page.

export type ZoomKind = "pages" | "text";

// The steps the buttons go by, and the bounds a pinch or the wheel goes within.
const STEPS = [0.5, 0.67, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3];
const LEAST = 0.5;
const MOST = 3;
const NATURAL = 1;
// How much a pinch, or a turn of the wheel with Ctrl held, zooms by. Chrome tells a pinch as
// such turns whose pixels add up to 100 times the natural logarithm of the fingers' scale, so
// at this rate the pages follow the fingers. A turn counts for no more than a step of this many
// pixels, so that a notch of a wheel, 100 pixels, zooms by about a fifth, not by e. A turn told
// in lines is taken at this many pixels a line.
const PINCH_RATE = 0.01;
const LARGEST_TURN = 20;
const LINE_PIXELS = 16;
// Turns this many milliseconds apart or closer are one gesture, which zooms from where the
// last turn left it, unrounded: turns too small to change the zoom by a whole percent add up.
const GESTURE_GAP = 300;
// A zoom is kept to whole percents.
export const PERCENT = 100;
// The shown zoom is near enough a step to count as on it.
const NEAR_STEP = 0.005;

// What each zoom makes smaller or larger: as its row is headed, and as its presses name it.
const HEADS: Record<ZoomKind, Words> = {
  pages: { zh: "页面大小", en: "Page size" },
  text: { zh: "文字大小", en: "Text size" },
};
const ZOOMED: Record<ZoomKind, Words> = {
  pages: { zh: "页面", en: "the pages" },
  text: { zh: "文字", en: "the text" },
};
const SMALLER: Words<(zoomed: string) => string> = {
  zh: (zoomed) => `缩小${zoomed}`,
  en: (zoomed) => `Make ${zoomed} smaller`,
};
const SMALLER_HINT: Words<(zoomed: string) => string> = {
  zh: (zoomed) => `缩小${zoomed}（也可按住 Ctrl 滚动滚轮，或双指捏合）`,
  en: (zoomed) => `Make ${zoomed} smaller (or hold Ctrl and turn the wheel, or pinch)`,
};
const NATURAL_SIZE: Words<(zoomed: string) => string> = {
  zh: (zoomed) => `${zoomed}恢复原大`,
  en: (zoomed) => `Return ${zoomed} to natural size`,
};
const AT_PERCENT: Words<(zoomed: string, percent: number) => string> = {
  zh: (zoomed, percent) => `${zoomed}现在是 ${percent}%，按下恢复原大`,
  en: (zoomed, percent) => `At ${percent}%. Press to return ${zoomed} to natural size.`,
};
const LARGER: Words<(zoomed: string) => string> = {
  zh: (zoomed) => `放大${zoomed}`,
  en: (zoomed) => `Make ${zoomed} larger`,
};
const LARGER_HINT: Words<(zoomed: string) => string> = {
  zh: (zoomed) => `放大${zoomed}（也可按住 Ctrl 滚动滚轮，或双指张开）`,
  en: (zoomed) => `Make ${zoomed} larger (or hold Ctrl and turn the wheel, or spread two fingers)`,
};

const listeners = new Set<() => void>();

function keyOf(kind: ZoomKind): string {
  return `infonium.zoom.${kind}`;
}

// The zooms are the device's, and stay when an account signs out.
for (const kind of Object.keys(HEADS) as ZoomKind[]) {
  deviceKey(keyOf(kind));
}

function bounded(zoom: number): number {
  return Math.round(Math.min(MOST, Math.max(LEAST, zoom)) * PERCENT) / PERCENT;
}

function storedZoom(kind: ZoomKind): number {
  const value = Number(localStorage.getItem(keyOf(kind)));
  return Number.isFinite(value) && value > 0 ? bounded(value) : NATURAL;
}

// Another window of the app that changes a zoom changes it here too.
function onZoomChange(notify: () => void): () => void {
  listeners.add(notify);
  addEventListener("storage", notify);
  return () => {
    listeners.delete(notify);
    removeEventListener("storage", notify);
  };
}

export function chooseZoom(kind: ZoomKind, zoom: number): void {
  localStorage.setItem(keyOf(kind), String(bounded(zoom)));
  listeners.forEach((notify) => notify());
}

export function useZoom(kind: ZoomKind): number {
  return useSyncExternalStore(onZoomChange, () => storedZoom(kind));
}

// The next step up or down from a zoom, which may lie between steps.
function stepped(zoom: number, up: boolean): number {
  const next = up
    ? STEPS.find((step) => step > zoom + NEAR_STEP)
    : [...STEPS].reverse().find((step) => step < zoom - NEAR_STEP);
  return next ?? (up ? MOST : LEAST);
}

// Ctrl held with the wheel, or a pinch, which the browser tells as the same, zooms what the
// element shows, and not the window; the zoom it comes to is told first, with the event, to
// whoever keeps a place still while it changes.
export function useWheelZoom(
  element: RefObject<HTMLElement | null>,
  kind: ZoomKind,
  onZooming: ((event: WheelEvent) => void) | undefined,
): void {
  const gesture = useRef<{ zoom: number; at: number }>(undefined);
  useEffect(() => {
    const shown = element.current;
    if (shown === null) {
      return;
    }
    const wheeled = (event: WheelEvent) => {
      if (!event.ctrlKey) {
        return;
      }
      event.preventDefault();
      const last = gesture.current;
      const from =
        last !== undefined && event.timeStamp - last.at <= GESTURE_GAP
          ? last.zoom
          : storedZoom(kind);
      const pixels =
        event.deltaMode === WheelEvent.DOM_DELTA_LINE ? event.deltaY * LINE_PIXELS : event.deltaY;
      const turn = Math.min(LARGEST_TURN, Math.max(-LARGEST_TURN, pixels));
      const zoom = Math.min(MOST, Math.max(LEAST, from * Math.exp(-turn * PINCH_RATE)));
      gesture.current = { zoom, at: event.timeStamp };
      if (bounded(zoom) !== storedZoom(kind)) {
        onZooming?.(event);
        chooseZoom(kind, zoom);
      }
    };
    shown.addEventListener("wheel", wheeled, { passive: false });
    return () => shown.removeEventListener("wheel", wheeled);
  }, [element, kind, onZooming]);
}

// The zoom of what the reader shows, under its name: smaller, the zoom itself, which returns to the
// natural size when pressed, and larger. A press that has come to its bound can be pressed no more
// but keeps the keyboard, as a disabled button would not.
export function ZoomControl({ kind }: { kind: ZoomKind }) {
  const say = useWords();
  const zoom = useZoom(kind);
  const percent = Math.round(zoom * PERCENT);
  const head = say(HEADS[kind]);
  const zoomed = say(ZOOMED[kind]);
  return (
    <div className="zoom-row" role="group" aria-label={head}>
      <span aria-hidden="true">{head}</span>
      <div className="zoom-control">
        <button
          type="button"
          className="icon"
          onClick={() => chooseZoom(kind, stepped(zoom, false))}
          aria-disabled={zoom <= LEAST}
          aria-label={say(SMALLER)(zoomed)}
          title={say(SMALLER_HINT)(zoomed)}
        >
          −
        </button>
        <button
          type="button"
          className="zoom-value quiet"
          onClick={() => chooseZoom(kind, NATURAL)}
          title={say(NATURAL_SIZE)(zoomed)}
          aria-label={say(AT_PERCENT)(zoomed, percent)}
        >
          {percent}%
        </button>
        <button
          type="button"
          className="icon"
          onClick={() => chooseZoom(kind, stepped(zoom, true))}
          aria-disabled={zoom >= MOST}
          aria-label={say(LARGER)(zoomed)}
          title={say(LARGER_HINT)(zoomed)}
        >
          +
        </button>
      </div>
    </div>
  );
}
