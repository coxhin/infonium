import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  type ReactNode,
  type RefObject,
} from "react";
import {
  anchorsOf,
  type Anchors,
  type Highlight,
  type ItemHighlights as HeldHighlights,
} from "./client";
import type { Opener } from "./chat";
import type { Citing } from "./citing";
import { choseInList, HighlightEntry, type EntryActions } from "./highlightentry";
import {
  openHighlight,
  readHighlightsAgain,
  useHighlights,
  useHighlightsBehind,
  useLibraryHighlights,
  useOpenedHighlight,
  type Opened,
} from "./highlights";
import { itemLink, revisionLink } from "./links";
import type { Loaded } from "./loading";
import type { PutDown } from "./notes";
import type { Seat } from "./seat";
import { useWords, wordsNow, type Words } from "./words";

const HOW_TO_MARK: Words = {
  zh: "在原文里选中一段文字，按出现的「高亮」就能标上；标上的段落会列在这里，可以写批注，也可以记到笔记。",
  en: "Select words in the source and press Highlight to mark them. Marked passages are listed here, where you can comment on them or add them to a note.",
};
const BEHIND: Words = {
  zh: "没能重新读取高亮，下面的列表可能不是最新的。",
  en: "The highlights could not be read again, so the list below may be out of date.",
};
const ONCE_OPEN: Words = {
  zh: "原文打开后，这里列出它的高亮。",
  en: "Once the item is open, its highlights are listed here.",
};
const READING: Words = { zh: "正在读取高亮…", en: "Reading the highlights…" };
const ITEM_UNREAD: Words = {
  zh: "读不到这一篇的高亮：",
  en: "The highlights of this item could not be read: ",
};
const ITEM_UNMARKED: Words<(howTo: string) => string> = {
  zh: (howTo) => `这一篇还没有高亮。${howTo}`,
  en: (howTo) => `This item has no highlights yet. ${howTo}`,
};
const ITEM_LIST: Words = { zh: "这一篇的高亮", en: "Highlights of this item" };
const LIBRARY_UNREAD: Words = {
  zh: "读不到库里的高亮：",
  en: "The highlights of the library could not be read: ",
};
const LIBRARY_UNMARKED: Words<(howTo: string) => string> = {
  zh: (howTo) => `库里还没有高亮。打开一篇，${howTo}`,
  en: (howTo) => `The library has no highlights yet. Open an item. ${howTo}`,
};
const LIBRARY_LIST: Words = { zh: "库里各篇的高亮", en: "Highlights of every item in the library" };
const NO_NOTE_OPEN: Words = { zh: "没有打开的笔记", en: "No note is open" };
const HIGHLIGHTS: Words<(count: number) => string> = {
  zh: (count) => `${count} 条`,
  en: (count) => (count === 1 ? "1 highlight" : `${count} highlights`),
};

// What an entry asks of its list, made once and reading the latest of what it needs, so that
// a list drawn again does not draw its entries again. A list given an opener opens the item a
// highlight lies in; one without shows the highlight in the item on show.
function useEntryActions(
  current: () => { citing: Citing; onOpen: Opener | undefined },
  list: RefObject<HTMLElement | null>,
): EntryActions {
  const latest = useRef(current);
  useLayoutEffect(() => {
    latest.current = current;
  });
  return useMemo<EntryActions>(
    () => ({
      press(highlight) {
        const { citing, onOpen } = latest.current();
        if (highlight.standing.kind !== "found") {
          return;
        }
        const anchors = anchorsOf(highlight.standing.passage);
        openHighlight(
          choseInList({ itemId: highlight.item, highlightId: highlight.id, commenting: false }),
        );
        if (onOpen === undefined) {
          citing.point(anchors);
        } else {
          onOpen(highlight.item, anchors);
        }
      },
      openRevision(highlight) {
        const { citing } = latest.current();
        openHighlight(
          choseInList({ itemId: highlight.item, highlightId: highlight.id, commenting: false }),
        );
        citing.openInRevision(anchorsOf(highlight.passage), highlight.item, highlight.revision);
      },
      removed() {
        list.current?.focus();
      },
    }),
    [],
  );
}

// The entries of one item's highlights, in the order the service gives them. A list that shows a
// highlight's passage in the item on show tells which is pressed by the column's citing; one that
// opens the item does not.
function Entries({
  highlights,
  citing,
  opened,
  shown,
  actions,
}: {
  highlights: Highlight[];
  citing: Citing | undefined;
  opened: Opened | undefined;
  shown: boolean;
  actions: EntryActions;
}) {
  return highlights.map((highlight) => {
    const isOpened = opened?.itemId === highlight.item && opened.highlightId === highlight.id;
    const first =
      highlight.standing.kind === "found" ? highlight.standing.passage.anchors[0] : undefined;
    return (
      <HighlightEntry
        key={highlight.id}
        highlight={highlight}
        pressed={citing === undefined ? undefined : first !== undefined && citing.isPressed(first)}
        opened={isOpened}
        opening={isOpened && shown ? opened : undefined}
        actions={actions}
      />
    );
  });
}

// A list's place in the notebook, which keeps the keyboard when an entry in it goes away.
// It says quietly when the list could not be read again, so that the reader knows the list
// on show may be behind what the service holds.
function ListPlace({
  label,
  list,
  behind,
  children,
}: {
  label: string;
  list: RefObject<HTMLDivElement | null>;
  behind: boolean;
  children: ReactNode;
}) {
  const say = useWords();
  return (
    <div className="highlight-list" ref={list} tabIndex={-1} role="region" aria-label={label}>
      <p className="behind" role="status">
        {behind && say(BEHIND)}
      </p>
      {children}
    </div>
  );
}

function ItemHighlightsBody({
  documentId,
  highlights,
  children,
}: {
  documentId: string | undefined;
  highlights: Loaded<Highlight[]>;
  children: (highlights: Highlight[]) => ReactNode;
}) {
  const say = useWords();
  if (documentId === undefined) {
    return <p className="status">{say(ONCE_OPEN)}</p>;
  }
  switch (highlights.state) {
    case "loading":
      return <p className="status">{say(READING)}</p>;
    case "failed":
      return (
        <p className="status failed">
          {say(ITEM_UNREAD)}
          {highlights.reason}
        </p>
      );
    case "ready":
      return highlights.value.length === 0 ? (
        <p className="status">{say(ITEM_UNMARKED)(say(HOW_TO_MARK))}</p>
      ) : (
        children(highlights.value)
      );
  }
}

// The highlights of the item on show. Pressing one shows it in the reader.
export function ItemHighlights({
  itemId,
  seat,
  citing,
  shown,
}: {
  itemId: string;
  seat: Seat | undefined;
  citing: Citing;
  shown: boolean;
}) {
  const say = useWords();
  // Until the reader shows the item, the document its highlights stand in is not known. They
  // stand in what the item holds now, also while an earlier revision is on show, so turning to
  // one does not read them again.
  const documentId = seat?.itemId === itemId ? seat.holding : undefined;
  const highlights = useHighlights(itemId, documentId);
  const behind = useHighlightsBehind(itemId);
  // Another tab may have changed the item's highlights since they were read.
  useEffect(() => {
    if (shown && documentId !== undefined) {
      readHighlightsAgain(itemId);
    }
  }, [shown]);
  const opened = useOpenedHighlight();
  const list = useRef<HTMLDivElement>(null);
  const actions = useEntryActions(() => ({ citing, onOpen: undefined }), list);
  return (
    <ListPlace label={say(ITEM_LIST)} list={list} behind={behind}>
      <ItemHighlightsBody documentId={documentId} highlights={highlights}>
        {(value) => (
          <ul className="highlights">
            <Entries
              highlights={value}
              citing={citing}
              opened={opened}
              shown={shown}
              actions={actions}
            />
          </ul>
        )}
      </ItemHighlightsBody>
    </ListPlace>
  );
}

function LibraryHighlightsBody({
  library,
  children,
}: {
  library: Loaded<HeldHighlights[]>;
  children: (library: HeldHighlights[]) => ReactNode;
}) {
  const say = useWords();
  switch (library.state) {
    case "loading":
      return <p className="status">{say(READING)}</p>;
    case "failed":
      return (
        <p className="status failed">
          {say(LIBRARY_UNREAD)}
          {library.reason}
        </p>
      );
    case "ready":
      return library.value.length === 0 ? (
        <p className="status">{say(LIBRARY_UNMARKED)(say(HOW_TO_MARK))}</p>
      ) : (
        children(library.value)
      );
  }
}

// Every item's highlights, by item, read again each time the list is chosen, which is each time
// it comes on show unless said otherwise; an entry does what the list it stands in has it do.
function LibraryList({
  shown,
  chosen = shown,
  list,
  actions,
}: {
  shown: boolean;
  chosen?: boolean;
  list: RefObject<HTMLDivElement | null>;
  actions: EntryActions;
}) {
  const say = useWords();
  const library = useLibraryHighlights(chosen, shown);
  const behind = useHighlightsBehind(undefined);
  const opened = useOpenedHighlight();
  return (
    <ListPlace label={say(LIBRARY_LIST)} list={list} behind={behind}>
      <LibraryHighlightsBody library={library}>
        {(value) =>
          value.map((held) => (
            <section key={held.item} aria-labelledby={`highlights-of-${held.item}`}>
              <h3 id={`highlights-of-${held.item}`}>
                <a href={itemLink(held.item)}>{held.title}</a>
                <small>{say(HIGHLIGHTS)(held.highlights.length)}</small>
              </h3>
              <ul className="highlights">
                <Entries
                  highlights={held.highlights}
                  citing={undefined}
                  opened={opened}
                  shown={shown}
                  actions={actions}
                />
              </ul>
            </section>
          ))
        }
      </LibraryHighlightsBody>
    </ListPlace>
  );
}

// Every item's highlights, by item, with no item open beside the reader. Pressing a highlight
// opens its item at it.
export function LibraryHighlights({
  citing,
  shown,
  onOpen,
}: {
  citing: Citing;
  shown: boolean;
  onOpen: Opener;
}) {
  const list = useRef<HTMLDivElement>(null);
  const actions = useEntryActions(() => ({ citing, onOpen }), list);
  return <LibraryList shown={shown} list={list} actions={actions} />;
}

// Every item's highlights, by item, in the notes space, read as the list is chosen, and not again
// as the space comes on show. Pressing a highlight turns to the reading space at it, as a
// highlight marked in a revision that the item has lost turns to that revision; 记到笔记 puts it as
// the space puts excerpts, at the cursor of the note on show.
export function SpaceHighlights({
  chosen,
  shown,
  onTurn,
  put,
}: {
  chosen: boolean;
  shown: boolean;
  onTurn: (itemId: string, anchors: Anchors, link: string) => void;
  put: PutDown | undefined;
}) {
  const list = useRef<HTMLDivElement>(null);
  const latest = useRef({ onTurn, put });
  useLayoutEffect(() => {
    latest.current = { onTurn, put };
  });
  const actions = useMemo<EntryActions>(
    () => ({
      press(highlight) {
        if (highlight.standing.kind === "found") {
          const anchors = anchorsOf(highlight.standing.passage);
          latest.current.onTurn(highlight.item, anchors, itemLink(highlight.item));
        }
      },
      openRevision(highlight) {
        latest.current.onTurn(
          highlight.item,
          anchorsOf(highlight.passage),
          revisionLink(highlight.item, highlight.revision),
        );
      },
      removed() {
        list.current?.focus();
      },
      put: (excerpt) =>
        latest.current.put === undefined
          ? Promise.reject(new Error(wordsNow(NO_NOTE_OPEN)))
          : latest.current.put(excerpt),
    }),
    [],
  );
  return <LibraryList shown={shown} chosen={chosen} list={list} actions={actions} />;
}
