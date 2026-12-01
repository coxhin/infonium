import { useEffect, useLayoutEffect, useRef, type ReactNode, type RefObject } from "react";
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
const READ = "main > .view";

// The pane says while what is read is pressed. Safari's own saying of it, the pseudo-class, ends once
// the element that was pressed is drawn anew, as a block is when its formulas are.
function usePressedSaid(pane: RefObject<HTMLElement | null>): void {
  useEffect(() => {
    const own = new AbortController();
    const heard = { capture: true, signal: own.signal };
    const pressed = ({ target }: Event) =>
      pane.current?.toggleAttribute(PRESSED, (target as Element).closest(READ) !== null);
    const letGo = ({ buttons }: PointerEvent) =>
      buttons === 0 && pane.current?.removeAttribute(PRESSED);
    pane.current?.addEventListener("pointerdown", pressed, heard);
    addEventListener("pointerup", letGo, heard);
    addEventListener("pointercancel", letGo, heard);
    addEventListener("pointermove", letGo, heard);
    return () => own.abort();
  }, []);
}

// The reader: its bar, and with it what stands at the head of the pane while what is read scrolls
// under it; what is read; and the status line, held at the pane's foot, where it stands under a
// short text too. At the end of the bar the column beside the reader is folded and unfolded,
// whatever the reader shows. In one column, where that column is a drawer with its own fold, the
// status line stands under the bar, only while it has something to tell, what the item is, at the
// line's end, is left out, and a reader with nothing in its bar has no bar.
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
  const pane = useRef<HTMLElement>(null);
  const head = useRef<HTMLDivElement>(null);
  const foot = useRef<HTMLDivElement>(null);

  usePressedSaid(pane);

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
  }, [oneColumn, bar === undefined]);

  return (
    <main ref={pane}>
      {(bar !== undefined || !oneColumn) && (
        <div ref={head} className="reading-head">
          <div className="reading-bar">
            {bar}
            {!oneColumn && <SideFoldControl />}
          </div>
          {oneColumn && told !== undefined && <StatusLine told={told} />}
          {underBar}
        </div>
      )}
      {children}
      {!oneColumn && <StatusLine ref={foot} told={told} extent={extent} />}
    </main>
  );
}
