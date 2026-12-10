import { useMemo, type ReactNode, type Ref } from "react";
import type { Block, ItemEntry } from "./client";
import { clockTime } from "./clocktime";
import { pagePlaces } from "./places";
import { ITEM_MEDIA_NAMES } from "./sidebarselection";
import { useWords, type Words } from "./words";
import { PERCENT } from "./readingzoom";
import { useZoom, type ZoomKind } from "./zoom";
import "./statusline.css";

// What follows a count of a PDF's pages or of a web page's blocks.
const PAGES: Words<(count: number) => string> = {
  zh: () => " 页",
  en: (count) => (count === 1 ? " page" : " pages"),
};
const PARAGRAPHS: Words<(count: number) => string> = {
  zh: () => " 段",
  en: (count) => (count === 1 ? " paragraph" : " paragraphs"),
};

// A figure among the words of the status line, in the face of figures.
export function Figure({ children }: { children: ReactNode }) {
  return <span className="figure">{children}</span>;
}

// The last page a PDF's text stands on, taken for how many pages there are until the view that
// shows them knows: the protocol does not count them.
function lastPage(blocks: Block[]): number {
  return blocks
    .flatMap((block) => pagePlaces(block.places))
    .reduce((count, { page }) => Math.max(count, page + 1), 0);
}

function Size({ kind }: { kind: ZoomKind }) {
  return <Figure>{Math.round(useZoom(kind) * PERCENT)}%</Figure>;
}

// What the item on show is, at the end of the status line: its medium; how much there is of it, a
// PDF's pages, a web page's blocks, or a recording's length, once its player has told it; and the
// size of the view on show, where the reader sets one.
export function Extent({
  entry: { media },
  blocks,
  pages,
  length,
  size,
}: {
  entry: ItemEntry;
  blocks: Block[];
  pages: number | undefined;
  length: number | undefined;
  size: ZoomKind | undefined;
}) {
  const say = useWords();
  const last = useMemo(() => lastPage(blocks), [blocks]);
  const isRecording = media === "recording";
  const count = media === "pdf" ? (pages ?? last) : blocks.length;
  return (
    <span className="extent">
      {media !== null && say(ITEM_MEDIA_NAMES[media])}
      {isRecording && length !== undefined && (
        <>
          {" · "}
          <Figure>{clockTime(length)}</Figure>
        </>
      )}
      {!isRecording && (
        <>
          {" · "}
          <Figure>{count}</Figure>
          {say(media === "pdf" ? PAGES : PARAGRAPHS)(count)}
        </>
      )}
      {size !== undefined && (
        <>
          {" · "}
          <Size kind={size} />
        </>
      )}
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
  extent?: ReactNode;
}) {
  return (
    <div ref={ref} className="status-line">
      <div className="standing">{told}</div>
      {extent}
    </div>
  );
}
