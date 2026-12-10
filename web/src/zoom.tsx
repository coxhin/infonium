import { useEffect, useSyncExternalStore, type RefObject } from "react";
import { kept, type Kept } from "./browserkeeping";
import {
  applyingZoom,
  boundedZoom,
  LEAST_ZOOM,
  listenForZoom,
  MOST_ZOOM,
  NATURAL_ZOOM,
  PERCENT,
  type ZoomPoint,
} from "./readingzoom";
import { useWords, type Words } from "./words";
import "./zoom.css";

// How large the reader shows a source, apart from the rest of the window: the pages of a PDF by
// their width, the text as a whole. Each keeps its own zoom, which is the reader's, not an
// item's: it stays as it was set when another item is opened, and over a reload of the page.

export type ZoomKind = "pages" | "text";

// The steps the buttons go by, and the bounds a pinch or the wheel goes within.
const STEPS = [0.5, 0.67, 0.75, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3];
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

// Where the browser keeps each zoom, which is the device's: it stays when an account signs out.
const KEPT_ZOOMS: Record<ZoomKind, Kept> = { pages: kept("zoom.pages"), text: kept("zoom.text") };

function storedZoom(kind: ZoomKind): number {
  const value = Number(KEPT_ZOOMS[kind].read());
  return Number.isFinite(value) && value > 0 ? boundedZoom(value) : NATURAL_ZOOM;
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
  KEPT_ZOOMS[kind].keep(String(boundedZoom(zoom)));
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
  return next ?? (up ? MOST_ZOOM : LEAST_ZOOM);
}

// Tell whoever keeps a place still where the gesture is centred before applying the zoom.
export function useReaderZoomInput(
  element: RefObject<HTMLElement | null>,
  kind: ZoomKind,
  onZooming: ((point: ZoomPoint) => void) | undefined,
): void {
  useEffect(() => {
    const shown = element.current;
    if (shown === null) {
      return;
    }
    return listenForZoom(
      shown,
      applyingZoom(
        () => storedZoom(kind),
        (zoom, point) => {
          onZooming?.(point);
          chooseZoom(kind, zoom);
        },
      ),
      kind === "pages" ? "all" : "wheel",
    );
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
          aria-disabled={zoom <= LEAST_ZOOM}
          aria-label={say(SMALLER)(zoomed)}
          title={say(SMALLER_HINT)(zoomed)}
        >
          −
        </button>
        <button
          type="button"
          className="zoom-value quiet"
          onClick={() => chooseZoom(kind, NATURAL_ZOOM)}
          title={say(NATURAL_SIZE)(zoomed)}
          aria-label={say(AT_PERCENT)(zoomed, percent)}
        >
          {percent}%
        </button>
        <button
          type="button"
          className="icon"
          onClick={() => chooseZoom(kind, stepped(zoom, true))}
          aria-disabled={zoom >= MOST_ZOOM}
          aria-label={say(LARGER)(zoomed)}
          title={say(LARGER_HINT)(zoomed)}
        >
          +
        </button>
      </div>
    </div>
  );
}
