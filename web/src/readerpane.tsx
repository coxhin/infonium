import { useLayoutEffect, useRef, type ReactNode } from "react";
import { useOneColumn } from "./onecolumn";
import { SideFoldControl } from "./sidefold";
import { StatusLine } from "./statusline";
import "./reading.css";

// How much of the reader its head and its foot cover, in pixels, as the stylesheets read it: on the
// reader or, in one column, where the page scrolls, on the page, whose foot the column beside the
// reader covers (side.css).
const HEAD_COVERS = "--head-covers";
const FOOT_COVERS = "--foot-covers";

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

  // Measured as the pane is drawn, before a view brings anything into view.
  useLayoutEffect(() => {
    const scroller = oneColumn ? document.documentElement : pane.current;
    const covering = [
      { name: HEAD_COVERS, element: head.current },
      { name: FOOT_COVERS, element: foot.current },
    ].filter(({ element }) => element !== null);
    const measure = () =>
      covering.forEach(({ name, element }) =>
        scroller?.style.setProperty(name, `${element?.offsetHeight ?? 0}px`),
      );
    measure();
    const resized = new ResizeObserver(measure);
    covering.forEach(({ element }) => element !== null && resized.observe(element));
    return () => {
      resized.disconnect();
      covering.forEach(({ name }) => scroller?.style.removeProperty(name));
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
          {oneColumn && told !== undefined && <StatusLine told={told} extent={undefined} />}
          {underBar}
        </div>
      )}
      {children}
      {!oneColumn && <StatusLine ref={foot} told={told} extent={extent} />}
    </main>
  );
}
