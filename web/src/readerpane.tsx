import { useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";
import { LayerBar, usePhoneLayers } from "./phone";
import { setRoomAside } from "./scrolling";
import { SideFoldControl } from "./sidefold";
import { StatusLine } from "./statusline";
import { useOneColumn } from "./windowwidth";
import "./reading.css";

// How much of what scrolls the reader's head and its foot cover, in pixels, as the stylesheets read
// it (reading.css). In one column the foot is covered by the column beside the reader, which tells it
// (side.css).
const HEAD_COVERS = "--head-covers";
const FOOT_COVERS = "--foot-covers";

// That what is read is pressed, as the stylesheet reads it (reading.css).
const PRESSED = "data-pressed";
const READ = "main > :not(.reading-head, .status-line)";

// The pane says while what is read is pressed by what can drag over words: a finger cannot, and
// every touch would cost the parts that are told of it their drawing. It is over once what was
// pressed is dragged itself, as words selected before are. Safari's own saying of it, the
// pseudo-class, ends once the element that was pressed is drawn anew, as a block is when its
// formulas are.
function usePressedSaid(pane: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const own = new AbortController();
    const heard = { capture: true, signal: own.signal };
    const pressed = ({ target, pointerType }: PointerEvent) =>
      pane.current?.toggleAttribute(
        PRESSED,
        pointerType !== "touch" && (target as Element).closest(READ) !== null,
      );
    const over = () => pane.current?.removeAttribute(PRESSED);
    const letGo = ({ buttons }: PointerEvent) => buttons === 0 && over();
    pane.current?.addEventListener("pointerdown", pressed, heard);
    addEventListener("pointerup", letGo, heard);
    addEventListener("pointercancel", letGo, heard);
    addEventListener("pointermove", letGo, heard);
    addEventListener("dragstart", over, heard);
    return () => own.abort();
  }, []);
}

// Where no key goes on by a page, as it types there or moves in what is typed.
const TYPED_IN = 'input, textarea, select, [contenteditable="true"]';

// Whether a key goes on by a page, as on a Mac an arrow does with Option.
function goesByAPage({ key, altKey, target }: KeyboardEvent): boolean {
  return (
    ([" ", "PageDown", "PageUp"].includes(key) ||
      (altKey && ["ArrowDown", "ArrowUp"].includes(key))) &&
    !(target instanceof Element && target.closest(TYPED_IN) !== null)
  );
}

// A page is as much as is shown uncovered, wherever the keyboard is: while a key that goes on by one
// is down, the room is set aside also where the keyboard is in what covers it. The key is heard once
// the app has heard it, which may take it for something else.
function usePagesUncovered(pane: RefObject<HTMLElement | null>, oneColumn: boolean): void {
  useEffect(() => {
    const scroller = oneColumn ? document.documentElement : pane.current;
    if (scroller === null) {
      return undefined;
    }
    const own = new AbortController();
    const { signal } = own;
    const keyed = (event: KeyboardEvent) =>
      setRoomAside(scroller, goesByAPage(event) && !event.defaultPrevented);
    const over = () => setRoomAside(scroller, false);
    addEventListener("keydown", keyed, { signal });
    addEventListener("keyup", over, { capture: true, signal });
    addEventListener("blur", over, { signal });
    return () => {
      own.abort();
      over();
    };
  }, [oneColumn]);
}

// The reader: its bar, and with it what stands at the head of the pane while what is read scrolls
// under it; what is read; and the status line, held at the pane's foot, where it stands under a
// short text too. At the end of the bar the column beside the reader is folded and unfolded,
// whatever the reader shows. In one column, where that column is a drawer with its own fold, the
// status line stands under the bar, only while it has something to tell, what the item is, at the
// line's end, is left out, and a reader with nothing in its bar has no bar. On the phone, where the
// reader is the reading tab's third layer, the bar with ‹ to the list under it heads the pane.
export function ReaderPane({
  bar,
  told,
  extent,
  underBar,
  children,
}: {
  bar?: ReactNode;
  // What the status line tells, if anything.
  told?: ReactNode;
  extent?: ReactNode;
  // What stands at the head under the bar and the status line.
  underBar?: ReactNode;
  children: ReactNode;
}) {
  const oneColumn = useOneColumn();
  const layers = usePhoneLayers();
  const pane = useRef<HTMLElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const foot = useRef<HTMLDivElement>(null);

  usePressedSaid(pane);
  usePagesUncovered(pane, oneColumn);

  // Told to what scrolls the reader, the pane or in one column the window, and measured as the pane
  // is drawn, before a view brings anything into view.
  useLayoutEffect(() => {
    const scroller = oneColumn ? document.documentElement.style : pane.current?.style;
    const parts = [
      { name: HEAD_COVERS, part: head.current },
      { name: FOOT_COVERS, part: foot.current },
    ].flatMap(({ name, part }) => (part === null ? [] : [{ name, part }]));
    const measure = () =>
      parts.forEach(({ name, part }) => scroller?.setProperty(name, `${part.offsetHeight}px`));
    measure();
    const resized = new ResizeObserver(measure);
    parts.forEach(({ part }) => resized.observe(part));
    return () => {
      resized.disconnect();
      parts.forEach(({ name }) => scroller?.removeProperty(name));
    };
  }, [oneColumn, bar === undefined, layers === undefined]);

  return (
    <main ref={pane}>
      {(bar !== undefined || !oneColumn || layers !== undefined) && (
        <div ref={head} className="reading-head">
          <LayerBar to="list" />
          {(bar !== undefined || !oneColumn) && (
            <div className="reading-bar">
              {bar}
              {!oneColumn && <SideFoldControl />}
            </div>
          )}
          {oneColumn && told !== undefined && <StatusLine told={told} />}
          {underBar}
        </div>
      )}
      {children}
      {!oneColumn && <StatusLine ref={foot} told={told} extent={extent} />}
    </main>
  );
}
