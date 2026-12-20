import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { sourceLink, type PagePlace } from "./client";
import { PageText } from "./pagelines";
import { PageViewer, type PageMarks } from "./pages";
import type { PagePosition } from "./pageturning";
import { ReaderPane } from "./readerpane";
import { useWords, type Words } from "./words";

const NO_PLACES: PagePlace[] = [];
const RECOGNISING: Words = {
  zh: "正在识别文字，PDF 可能需要几分钟。识别完后可以看文本、高亮、翻译和提问。",
  en:
    "Recognising the text. A PDF may take a few minutes. Once that is done, you can read the " +
    "text, highlight, translate and ask questions.",
};

// Where the reader last stood in the pages of each item's file as it arrived, for the pages
// shown again, and those of the document read from it, to open at.
const arrivalPositions = new Map<string, PagePosition>();

// A PDF read for the first time, shown as it arrived while it is read: its pages alone, with
// nothing to mark, translate or point at until its document is read, under the reader's head as
// the item has it. Shown again, the pages open where the reader stood.
export function ArrivedPages({
  itemId,
  bar,
  underBar,
}: {
  itemId: string;
  bar?: ReactNode;
  underBar?: ReactNode;
}) {
  const say = useWords();
  const [opening] = useState(() => arrivalPositions.get(itemId));
  const marks = useMemo<PageMarks>(
    () => ({ text: new PageText([]), onPages: new Map(), blocks: new Map(), selecting: undefined }),
    [],
  );
  const turned = useCallback(
    (position: PagePosition) => arrivalPositions.set(itemId, position),
    [itemId],
  );
  return (
    <ReaderPane bar={bar} underBar={underBar}>
      <p className="pages-note">{say(RECOGNISING)}</p>
      <PageViewer
        source={sourceLink(itemId)}
        pointed={NO_PLACES}
        glow={undefined}
        inView
        overlays={undefined}
        comparison={undefined}
        marks={marks}
        opening={opening}
        onTurned={turned}
        onLinks={undefined}
        onCounted={undefined}
      />
    </ReaderPane>
  );
}

// Where the pages of the item's document open: where the reader stood in its file as it
// arrived, which is told once.
export function useArrivalPosition(itemId: string): PagePosition | undefined {
  const [position] = useState(() => arrivalPositions.get(itemId));
  useEffect(() => {
    arrivalPositions.delete(itemId);
  }, [itemId]);
  return position;
}
