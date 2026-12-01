import { Fragment, useMemo, type ReactNode, type Ref } from "react";
import type { Block, ItemEntry } from "./client";
import { clockTime } from "./clocktime";
import { pagePlaces } from "./places";
import { MEDIA_NAMES } from "./sidebarselection";
import { PERCENT, useZoom, type ZoomKind } from "./zoom";
import "./statusline.css";

// A figure among the words of the status line, in the face of figures.
export function Figure({ children }: { children: ReactNode }) {
  return <span className="figure">{children}</span>;
}

// The pages a PDF's text stands on, which the protocol does not count.
function pageCount(blocks: Block[]): number {
  return blocks
    .flatMap((block) => pagePlaces(block.places))
    .reduce((count, { page }) => Math.max(count, page + 1), 0);
}

// The size of the view on show.
function Size({ kind }: { kind: ZoomKind }) {
  return <Figure>{Math.round(useZoom(kind) * PERCENT)}%</Figure>;
}

// What the item on show is, at the end of the status line: its medium; how much there is of it, a
// PDF's pages, a web page's blocks, or a recording's length, once its player has told it; and the
// size of the view on show, where that view has one.
export function Extent({
  entry: { media },
  blocks,
  length,
  size,
}: {
  entry: ItemEntry;
  blocks: Block[];
  length: number | undefined;
  size: ZoomKind | undefined;
}) {
  const pages = useMemo(() => (media === "pdf" ? pageCount(blocks) : 0), [media, blocks]);
  const parts: ReactNode[] = [];
  if (media !== null) {
    parts.push(MEDIA_NAMES[media]);
  }
  if (media === "pdf") {
    parts.push(
      <>
        <Figure>{pages}</Figure> 页
      </>,
    );
  } else if (media === "recording") {
    if (length !== undefined) {
      parts.push(<Figure>{clockTime(length)}</Figure>);
    }
  } else {
    parts.push(
      <>
        <Figure>{blocks.length}</Figure> 段
      </>,
    );
  }
  if (size !== undefined) {
    parts.push(<Size kind={size} />);
  }
  return (
    <span className="extent">
      {parts.map((part, index) => (
        <Fragment key={index}>
          {index > 0 && " · "}
          {part}
        </Fragment>
      ))}
    </span>
  );
}

// The line that says how what is read stands: at its left what is told of it, at its right what
// it is.
export function StatusLine({
  ref,
  told,
  extent,
}: {
  ref?: Ref<HTMLDivElement>;
  told: ReactNode;
  extent: ReactNode;
}) {
  return (
    <div ref={ref} className="status-line">
      <div className="standing">{told}</div>
      {extent}
    </div>
  );
}
