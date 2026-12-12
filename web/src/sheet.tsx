import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type RefObject,
} from "react";
import { footSettles, holdAtFoot } from "./scrolling";
import { useWords, type Words } from "./words";
import "./heard.css";
import "./sheet.css";

// In one column a column that stands beside the text in a wide window, the column beside the
// reader or what stands beside a note in the notes space, is a sheet held at the window's foot over
// the text, at one of three heights: collapsed to its handle or tabs, at half the window's height,
// or full, up to just under the head of what it stands over (sheet.css). The column says when it
// stands so and opens it, as a tab pressed in the bar does at half height. Its handle, or its bar,
// dragged, moves it with the finger; let go, it settles at the height nearest, or, flicked, at the
// next one the flick goes towards. A press on the handle takes it to the next height, round from
// full to collapsed, and ↑ and ↓ on the handle one height up and down. Escape collapses an open
// sheet and gives the keyboard back to the text, and a screen reader is told each height the
// reader takes it to. What is measured against the sheet, as a passage brought into view above it,
// is measured where its top settles, not where it is on its way (scrolling.ts).

export type SheetHeight = "collapsed" | "half" | "full";
const HEIGHTS: readonly SheetHeight[] = ["collapsed", "half", "full"];

export type Sheet = {
  // Whether the column is a sheet now.
  stands: boolean;
  height: SheetHeight;
  // The height the reader last took it to, which a screen reader is told, if any.
  moved: SheetHeight | undefined;
  to: (height: SheetHeight) => void;
  // Brings it down to half height from full, as a citation pressed in it does, so that the passage
  // it points at shows above it.
  lower: () => void;
  // The column's element.
  own: RefObject<HTMLElement | null>;
};

// What the stylesheet draws a sheet by: its height, and that a finger moves it.
const DRAGGING = "data-dragging";
// What a drag starts on: the handle's strip and the bar of tabs.
const DRAGS = ".sheet-grip, .sheet-bar";
// What the stylesheet sizes at each height, to be measured.
const MEASURES = ".sheet-heights > [data-height]";
// How far a finger moves before the sheet follows it, so that a press on a tab stays a press, in
// pixels; how fast a flick is, in pixels a millisecond; and over how long a finger's speed is
// measured as it lets go, in milliseconds.
const SLOP = 6;
const FLICK = 0.5;
const SPEED_MS = 100;
// How far past the lowest and the highest height a finger draws the sheet, as a share of how far
// it goes past them.
const PAST = 1 / 3;
// How long after a drag a click is the drag's own, in milliseconds: a drag let go on a tab is no
// press of it.
const CLICK_AFTER_DRAG_MS = 400;
// What takes the keyboard back from a sheet that Escape collapses, where nothing outside it held
// the keyboard before: what the press that opened it would.
const FOCUSABLE = "a[href], button, input, select, textarea, [tabindex]";
// The key code a browser gives a key that an input method takes while it composes.
const COMPOSING_KEY_CODE = 229;

const HEIGHT_NAMES: Record<SheetHeight, Words> = {
  collapsed: { zh: "收起", en: "collapsed" },
  half: { zh: "半高", en: "half height" },
  full: { zh: "全高", en: "full height" },
};
const HANDLE: Words<(height: string) => string> = {
  zh: (height) => `面板高度：${height}`,
  en: (height) => `Panel height: ${height}`,
};
const DRAG: Words = {
  zh: "拖动或按下，改变面板的高度",
  en: "Drag or press to change the panel's height",
};
const TOLD: Record<SheetHeight, Words> = {
  collapsed: { zh: "面板已收起", en: "Panel collapsed" },
  half: { zh: "面板在半高", en: "Panel at half height" },
  full: { zh: "面板在全高", en: "Panel at full height" },
};

type Heights = Record<SheetHeight, number>;

// The heights the stylesheet gives the sheet now, in pixels.
function heightsOf(element: HTMLElement): Heights {
  const heights: Heights = { collapsed: 0, half: 0, full: 0 };
  element.querySelectorAll<HTMLElement>(MEASURES).forEach((measure) => {
    const name = measure.dataset.height as SheetHeight;
    heights[name] = measure.getBoundingClientRect().height;
  });
  return heights;
}

// Where a sheet let go at a height settles, given how fast the finger moved it up (or, below
// nothing, down): the next height the flick goes towards, or the nearest.
function settledAt(at: number, speed: number, heights: Heights): SheetHeight {
  const stops = HEIGHTS.map((name) => ({ name, at: heights[name] }));
  if (Math.abs(speed) >= FLICK) {
    const ahead =
      speed > 0
        ? stops.find((stop) => stop.at > at + 1)
        : [...stops].reverse().find((stop) => stop.at < at - 1);
    if (ahead !== undefined) {
      return ahead.name;
    }
  }
  return stops.reduce((near, stop) =>
    Math.abs(stop.at - at) < Math.abs(near.at - at) ? stop : near,
  ).name;
}

function shown(element: HTMLElement): boolean {
  return element.isConnected && element.closest("[inert]") === null && element.checkVisibility();
}

type Drag = {
  pointer: number;
  startY: number;
  startHeight: number;
  heights: Heights | undefined;
  // Where the finger was, and when, over the last moments of the drag.
  trail: { at: number; y: number }[];
};

// A column's sheet, while it stands: the text is what takes the keyboard back on Escape, where
// nothing outside the sheet held it before. It starts collapsed, and is collapsed again each time
// it stops standing.
export function useSheet(stands: boolean, text: string, focusHandle = false): Sheet {
  const own = useRef<HTMLElement>(null);
  const [height, setHeight] = useState<SheetHeight>("collapsed");
  const [moved, setMoved] = useState<SheetHeight>();
  // Where the sheet is going, at once, before it is drawn there.
  const going = useRef<SheetHeight>("collapsed");
  // What held the keyboard last outside the sheet, in the space the sheet stands in.
  const left = useRef<HTMLElement | undefined>(undefined);

  // What is measured against the sheet is measured again where it settles, before the page is laid
  // out with it there (scrolling.ts).
  function to(next: SheetHeight) {
    // Keep the focused tab. If the control itself goes away, hand focus to the handle first.
    const element = own.current;
    const held = document.activeElement;
    if (
      focusHandle &&
      next === "collapsed" &&
      held !== null &&
      element?.contains(held) &&
      !held.matches('.sheet-bar [role="tab"]')
    ) {
      element.querySelector<HTMLElement>(".sheet-handle")?.focus({ preventScroll: true });
    }
    going.current = next;
    footSettles();
    setHeight(next);
    setMoved(next);
  }

  useLayoutEffect(() => {
    if (!stands) {
      going.current = "collapsed";
      setHeight("collapsed");
      setMoved(undefined);
    }
  }, [stands]);

  // The sheet's top, where it settles, covers what the window shows. At full height it covers what
  // the page leaves room for at half, the text keeping its place under it (sheet.css), so what is
  // measured against it is measured as against the sheet at half height: the kept page's frame,
  // sized while the sheet is at full height, is not left the shortest a frame is at half.
  useLayoutEffect(() => {
    const element = own.current;
    if (!stands || element === null) {
      return undefined;
    }
    holdAtFoot(element, () =>
      element.getClientRects().length === 0
        ? undefined
        : element.getBoundingClientRect().bottom -
          heightsOf(element)[going.current === "full" ? "half" : going.current],
    );
    return () => holdAtFoot(element, undefined);
  }, [stands]);

  // Collapsed with the keyboard in what it no longer shows, as by a finger on the handle, which
  // takes no keyboard, it hands the keyboard to the tab chosen in its bar.
  useLayoutEffect(() => {
    const element = own.current;
    const held = document.activeElement;
    if (
      height === "collapsed" &&
      element !== null &&
      held instanceof HTMLElement &&
      element.contains(held) &&
      held.closest(DRAGS) === null
    ) {
      element.querySelector<HTMLElement>('.sheet-bar [aria-selected="true"]')?.focus();
    }
  }, [height]);

  useEffect(() => {
    const element = own.current;
    if (!stands || element === null) {
      return undefined;
    }
    const listening = new AbortController();
    const { signal } = listening;
    const space = element.closest(".space");

    document.addEventListener(
      "focusin",
      ({ target }) => {
        if (target instanceof HTMLElement && !element.contains(target) && space?.contains(target)) {
          left.current = target;
        }
      },
      { signal },
    );

    // Escape is heard once the app has heard it, which may have taken it for something of its
    // own, as a field gives up what was typed in it; one an input method takes while it composes
    // is the method's, which cancels the composition.
    function giveBack() {
      const before = left.current;
      if (before !== undefined && shown(before)) {
        before.focus({ preventScroll: true });
        return;
      }
      const found = space?.querySelector<HTMLElement>(text);
      if (found) {
        if (!found.matches(FOCUSABLE) && !found.isContentEditable) {
          found.tabIndex = -1;
        }
        found.focus({ preventScroll: true });
      }
    }
    document.addEventListener(
      "keydown",
      (event) => {
        const { target } = event;
        if (
          event.key !== "Escape" ||
          event.defaultPrevented ||
          event.isComposing ||
          event.keyCode === COMPOSING_KEY_CODE ||
          going.current === "collapsed" ||
          !(target instanceof Node) ||
          !(
            element.contains(target) ||
            (target === document.body && space?.getAttribute("data-shown") === "true")
          )
        ) {
          return;
        }
        event.preventDefault();
        giveBack();
        to("collapsed");
      },
      { signal },
    );

    // A drag: the finger pressed on the handle's strip or the bar moves the sheet once it has moved
    // further than a press does, and the sheet follows it from then on, wherever the finger goes:
    // it is heard by the document from the press on, as a mouse's pointer leaves the sheet with
    // nothing holding it there, and is held by the sheet once it moves it.
    let drag: Drag | undefined;
    let swallowing = false;
    let swallowed: ReturnType<typeof setTimeout> | undefined;
    element.addEventListener(
      "pointerdown",
      (event) => {
        swallowing = false;
        if (
          !event.isPrimary ||
          event.button !== 0 ||
          !(event.target instanceof Element) ||
          event.target.closest(DRAGS) === null
        ) {
          return;
        }
        drag = {
          pointer: event.pointerId,
          startY: event.clientY,
          startHeight: element.getBoundingClientRect().height,
          heights: undefined,
          trail: [{ at: event.timeStamp, y: event.clientY }],
        };
      },
      { signal },
    );
    document.addEventListener(
      "pointermove",
      (event) => {
        if (drag?.pointer !== event.pointerId) {
          return;
        }
        const up = drag.startY - event.clientY;
        if (drag.heights === undefined) {
          if (Math.abs(up) < SLOP) {
            return;
          }
          drag.heights = heightsOf(element);
          element.setPointerCapture(event.pointerId);
          element.setAttribute(DRAGGING, "");
        }
        drag.trail.push({ at: event.timeStamp, y: event.clientY });
        while ((drag.trail[0]?.at ?? event.timeStamp) < event.timeStamp - SPEED_MS) {
          drag.trail.shift();
        }
        const { collapsed, full } = drag.heights;
        const wanted = drag.startHeight + up;
        const drawn =
          wanted < collapsed
            ? collapsed - (collapsed - wanted) * PAST
            : wanted > full
              ? full + (wanted - full) * PAST
              : wanted;
        element.style.height = `${drawn}px`;
      },
      { signal },
    );
    const letGo = (event: PointerEvent) => {
      const done = drag;
      if (done?.pointer !== event.pointerId) {
        return;
      }
      drag = undefined;
      if (done.heights === undefined) {
        return;
      }
      // A pinch can take over from a drag. Return to the height the reader had chosen.
      if (event.type === "pointercancel") {
        element.removeAttribute(DRAGGING);
        element.style.height = "";
        return;
      }
      swallowing = true;
      clearTimeout(swallowed);
      swallowed = setTimeout(() => {
        swallowing = false;
      }, CLICK_AFTER_DRAG_MS);
      const [first] = done.trail;
      const last = done.trail.at(-1);
      const speed =
        first !== undefined && last !== undefined && last.at > first.at
          ? (first.y - last.y) / (last.at - first.at)
          : 0;
      const next = settledAt(element.getBoundingClientRect().height, speed, done.heights);
      // The height the sheet settles at is drawn in the same frame as the finger's is let go,
      // so that it springs there from where the finger left it; what is measured against it is
      // measured first, while the page is laid out as it was.
      to(next);
      element.setAttribute("data-sheet", next);
      element.removeAttribute(DRAGGING);
      element.style.height = "";
    };
    document.addEventListener("pointerup", letGo, { signal });
    document.addEventListener("pointercancel", letGo, { signal });
    element.addEventListener(
      "click",
      (event) => {
        if (swallowing && event.detail > 0) {
          swallowing = false;
          event.stopPropagation();
          event.preventDefault();
        }
      },
      { capture: true, signal },
    );
    return () => {
      listening.abort();
      clearTimeout(swallowed);
      element.removeAttribute(DRAGGING);
      element.style.height = "";
    };
  }, [stands, focusHandle]);

  return {
    stands,
    height,
    moved,
    to,
    lower: () => {
      if (going.current === "full") {
        to("half");
      }
    },
    own,
  };
}

// The handle at the top of a sheet, with what measures the sheet's heights and what tells a
// screen reader the height the reader took it to.
export function SheetHandle({ sheet, label }: { sheet: Sheet; label?: string }) {
  const say = useWords();
  const at = HEIGHTS.indexOf(sheet.height);
  const heightLabel = say(HANDLE)(say(HEIGHT_NAMES[sheet.height]));

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
    const step = { ArrowUp: 1, ArrowDown: -1 }[event.key];
    if (step === undefined || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) {
      return;
    }
    event.preventDefault();
    const next = HEIGHTS[at + step];
    if (next !== undefined) {
      sheet.to(next);
    }
  }

  return (
    <div className="sheet-grip">
      <button
        type="button"
        className="sheet-handle"
        aria-label={label ?? heightLabel}
        aria-description={label === undefined ? undefined : heightLabel}
        aria-expanded={label === undefined ? undefined : sheet.height !== "collapsed"}
        title={say(DRAG)}
        onClick={() => sheet.to(HEIGHTS[(at + 1) % HEIGHTS.length] ?? "collapsed")}
        onKeyDown={onKeyDown}
      />
      <div className="sheet-heights" aria-hidden="true">
        {HEIGHTS.map((name) => (
          <i key={name} data-height={name} />
        ))}
      </div>
      <p className="heard" role="status">
        {sheet.moved !== undefined && say(TOLD[sheet.moved])}
      </p>
    </div>
  );
}
