import { useLayoutEffect, useRef, type ReactNode } from "react";
import { SideFoldControl } from "./sidefold";
import { StatusLine } from "./statusline";
import { useOneColumn } from "./windowwidth";
import "./reading.css";

// How much of what scrolls the reader's head and its foot cover, in pixels, as the stylesheets read
// it. In one column the foot is covered by the column beside the reader, which tells it (side.css).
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
    const own = pane.current?.style;
    const measure = () => {
      own?.setProperty(HEAD_COVERS, `${head.current?.offsetHeight ?? 0}px`);
      own?.setProperty(FOOT_COVERS, foot.current === null ? "" : `${foot.current.offsetHeight}px`);
    };
    measure();
    const resized = new ResizeObserver(measure);
    [head.current, foot.current].forEach((part) => part !== null && resized.observe(part));
    return () => resized.disconnect();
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
