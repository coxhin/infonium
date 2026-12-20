import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";
import type { Anchors } from "./client";
import { ChatPanel, type ScopeKind } from "./chat";
import { CitingNote, useCiting, type Citing, type Pointer } from "./citing";
import { ParagraphPanel, useComparisonLayout, useComparisonPanel } from "./comparisonpanel";
import { DigestPanel } from "./digest";
import { tookItemOpening, useItemOpening } from "./foundopening";
import { Announcer } from "./announce";
import { openedFrom } from "./menu";
import { MODEL_WORDS, ModelMenu, useModelChoice } from "./modelchoice";
import { NotebookPanel, useNotebookAsked } from "./notebook";
import { tookTurn, useTurn } from "./notes";
import { WorkMenu, type Contents } from "./pdfworks";
import { usePhoneLayers } from "./phone";
import { isOneColumn, useOneColumn, useSideEdge, useWidthPassed } from "./windowwidth";
import type { Seat, Unshown } from "./seat";
import { SheetHandle, useSheet, type Sheet } from "./sheet";
import { keyboardToReader } from "./scrolling";
import { SIDE_CONTENT_ID, SIDE_FOLD_CONTROL, SideEdgeControl, useSideFold } from "./sidefold";
import { useSidePreview } from "./sidepreview";
import { TabRow } from "./tabrow";
import { useWords, wordsNow, type Words } from "./words";
import "./side.css";

// What the reader tells of itself: its item, the document it shows, the document the item
// holds now, and the link it was opened by.
type Shown = Omit<Seat, "life" | "contents">;

type Seating = {
  seat: (shown: Shown) => Seat;
  unseat: (seat: Seat) => void;
  setContents: (documentId: string, contents: Contents | undefined) => void;
  pointer: RefObject<Pointer | undefined>;
  cannotShow: (unshown: Unshown) => void;
  canShow: (unshown: Unshown) => void;
  // How the reader says that a passage pointed at cannot be shown in the view that came on
  // show after it was pointed at; the column says it where it says every lost passage.
  lose: RefObject<((reason: string) => void) | undefined>;
};

const SeatingContext = createContext<Seating | undefined>(undefined);
export const SeatingProvider = SeatingContext.Provider;

const NOT_ON_SHOW: Words = { zh: "原文还没有打开", en: "The source is not open yet." };

// The column lives as long as the app, so that what it holds outlasts the reader of any one
// item: the tab on show, the conversations and their places. The reader tells it, through
// SidePanel, which document is on show and how to point into it.
export function useSeating(): {
  seating: Seating;
  seated: Seat | undefined;
  unshown: Unshown | undefined;
  pointer: Pointer;
} {
  const [seated, setSeated] = useState<Seat>();
  const [unshown, setUnshown] = useState<Unshown>();
  const current = useRef<Pointer>(undefined);
  const lose = useRef<(reason: string) => void>(undefined);
  const lives = useRef(0);
  const seating = useMemo<Seating>(
    () => ({
      seat: (shown) => {
        lives.current += 1;
        const seat = { ...shown, contents: undefined, life: lives.current };
        setSeated(seat);
        return seat;
      },
      unseat: (left) => {
        current.current = undefined;
        setSeated((held) => (held?.life === left.life ? undefined : held));
      },
      setContents: (documentId, contents) => {
        setSeated((held) => held?.documentId === documentId && held.contents !== contents
          ? { ...held, contents }
          : held);
      },
      pointer: current,
      cannotShow: setUnshown,
      canShow: (left) => setUnshown((held) => (held === left ? undefined : held)),
      lose,
    }),
    [],
  );
  const pointer = useMemo<Pointer>(
    () => ({
      show(anchors, view) {
        if (current.current === undefined) {
          throw new Error(wordsNow(NOT_ON_SHOW));
        }
        current.current.show(anchors, view);
      },
      hide() {
        current.current?.hide();
      },
    }),
    [],
  );
  return { seating, seated, unshown, pointer };
}

function useSeatingContext(): Seating {
  const seating = useContext(SeatingContext);
  if (seating === undefined) {
    throw new Error("the reader is drawn outside the app's SeatingProvider");
  }
  return seating;
}

// Tells the column, while an item is selected and cannot be shown, why not.
export function useCannotShow(itemId: string, reason: string | undefined): void {
  const seating = useSeatingContext();
  useEffect(() => {
    if (reason === undefined) {
      return undefined;
    }
    const unshown = { itemId, reason };
    seating.cannotShow(unshown);
    return () => seating.canShow(unshown);
  }, [itemId, reason]);
}

// How a view of the reader says that the passage pointed at cannot be shown in it.
export function useLosing(): (reason: string) => void {
  const seating = useSeatingContext();
  return useCallback((reason) => seating.lose.current?.(reason), [seating]);
}

// Where the reader of an item meets the column beside it: the column itself is drawn by the
// app, which keeps it while items come and go.
export function SidePanel({
  contents,
  itemId,
  documentId,
  holding,
  link,
  pointer,
}: {
  itemId: string;
  documentId: string;
  holding: string;
  link: string;
  pointer: Pointer;
  contents: Contents | undefined;
}) {
  const seating = useSeatingContext();
  // The reader's pointer is made anew at every render and knows what is in view then.
  useLayoutEffect(() => {
    seating.pointer.current = pointer;
  });
  useLayoutEffect(() => {
    const seat = seating.seat({ itemId, documentId, holding, link });
    return () => seating.unseat(seat);
  }, [itemId, documentId, holding, link]);
  // An assessment or a selection is still the same reader with the same citations.
  useLayoutEffect(() => {
    seating.setContents(documentId, contents);
  }, [itemId, documentId, holding, link, contents]);
  return null;
}

type Tab = "comparison" | "digest" | "chat" | "notes";
const TAB_NAMES: Record<Tab, Words> = {
  comparison: { zh: "对照", en: "Compare" },
  digest: { zh: "摘要", en: "Digest" },
  chat: { zh: "对话", en: "Chat" },
  notes: { zh: "笔记", en: "Notes" },
};
const DIGEST_TO_COME: Words = {
  zh: "原文打开后，这里显示它的摘要。",
  en: "Once a source is open, its digest is shown here.",
};
const READING_TOOLS: Words = { zh: "阅读工具", en: "Reading tools" };
// The tabs that are about one item, which cannot be chosen while none is open.
const ITEM_TABS: ReadonlySet<Tab> = new Set(["digest"]);

function tabId(tab: Tab): string {
  return `side-tab-${tab}`;
}

function panelId(tab: Tab): string {
  return `side-panel-${tab}`;
}

// What takes the keyboard back from the sheet the column is in one column, as Escape collapses it,
// where nothing in the reader held it before: the heading of the item.
const ITEM_HEADING = "main .reader :is(h1, h2, h3, h4, h5, h6)";

// The column's citing, which in one column first brings the sheet down to half height from full,
// so that the passage a press points at, in this item or another, shows above it.
function citingAbove(citing: Citing, sheet: Sheet): Citing {
  return {
    ...citing,
    point(anchors, view) {
      sheet.lower();
      citing.point(anchors, view);
    },
    awaitOpening(anchors, itemId) {
      sheet.lower();
      citing.awaitOpening(anchors, itemId);
    },
    openInRevision(anchors, itemId, revision) {
      sheet.lower();
      citing.openInRevision(anchors, itemId, revision);
    },
    opening: citing.opening && {
      ...citing.opening,
      open() {
        sheet.lower();
        citing.opening?.open();
      },
    },
  };
}

// The column beside the reader: the digest of the open item, the chat, and the notebook.
export function SideColumn({
  selected,
  seated,
  unshown,
  pointer,
  reading,
  onOpen,
}: {
  selected: string | undefined;
  seated: Seat | undefined;
  unshown: Unshown | undefined;
  pointer: Pointer;
  // Whether the reading space is on show, as the app draws the address.
  reading: boolean;
  onOpen: (itemId: string) => void;
}) {
  const say = useWords();
  const seating = useSeatingContext();
  // What the reader chose. With no item open, the library's chat is on show in place of a tab
  // about one item without being chosen, so that an item opened from the list shows what was
  // chosen before.
  const [chosen, setChosen] = useState<Tab>("digest");
  const [chosenScope, setChosenScope] = useState<ScopeKind>("item");
  const panel = useComparisonPanel();
  const { focus } = useComparisonLayout();
  const comparing = panel !== undefined && !panel.paired;
  const available = !comparing && chosen === "comparison" ? "digest" : chosen;
  const tab: Tab = selected === undefined && ITEM_TABS.has(available) ? "chat" : available;
  // Until the reader shows the selected item, the column points at nothing.
  const seat = seated?.itemId === selected ? seated : undefined;
  const pointing = useCiting(pointer, selected, seat, unshown);
  // The reader says why a passage is lost in words it has said already.
  useLayoutEffect(() => {
    seating.lose.current = (reason) => pointing.fail(() => reason);
  });

  // An open item's sheet starts at a handle and the names of the available tools. The notebook with no item
  // open keeps the sheet's usual tab bar. The column's desktop fold and the sheet's height are
  // independent.
  const oneColumn = useOneColumn();
  const layers = usePhoneLayers();
  const column = useSideFold();
  const folded = column.folded && !oneColumn;
  const [askedWithNone, setAskedWithNone] = useState(false);
  const readerTools = layers?.layer === 3 && selected !== undefined;
  const showing = selected !== undefined || askedWithNone;
  const sheet = useSheet(oneColumn && showing, ITEM_HEADING, readerTools);
  const edged = useSideEdge();
  const preview = useSidePreview(sheet.own, edged && folded && reading);
  const hidden = folded && !preview;
  useEffect(() => {
    if (selected !== undefined || sheet.height === "collapsed") {
      setAskedWithNone(false);
    }
  }, [selected, sheet.height]);
  const citing = citingAbove(pointing, sheet);

  // Opens the column where something in it is asked for: in one column the sheet at half height,
  // if it is not open, in the wide layout the folded column.
  function unfoldAsked() {
    if (!oneColumn) {
      column.unfoldAsked();
      return;
    }
    if (selected === undefined) {
      setAskedWithNone(true);
    }
    if (sheet.height === "collapsed") {
      sheet.to("half");
    }
  }

  // Tapping the paper opens this paragraph. Merely receiving another part of
  // the translation must never take the reader away from a note or a conversation.
  const request = comparing ? panel.request : undefined;
  const answered = useRef<object>(undefined);
  useLayoutEffect(() => {
    if (request !== undefined && request !== answered.current) {
      answered.current = request;
      setChosen("comparison");
      unfoldAsked();
    }
  }, [request]);

  // Changing language while comparing on a phone should give the space back
  // to the page, without opening a digest that was not requested.
  useLayoutEffect(() => {
    if (panel === undefined && chosen === "comparison") {
      setChosen("digest");
      if (sheet.stands && sheet.height !== "collapsed") {
        sheet.to("collapsed");
      }
    }
  }, [panel, chosen]);

  // Opens an item at a passage, which is shown once the item's reader is on show.
  function openAt(itemId: string, anchors: Anchors) {
    citing.awaitOpening(anchors, itemId);
    onOpen(itemId);
  }

  // A citation that opens another item leaves the reader in the conversation it was pressed
  // in: only the library's can cite another item. A citation into the selected item, whose
  // reader is not on show yet, changes nothing of what is on show.
  function openFromChat(itemId: string, anchors: Anchors) {
    if (itemId !== selected) {
      setChosen("chat");
      setChosenScope("library");
    }
    openAt(itemId, anchors);
  }

  function press(name: Tab) {
    if (sheet.stands) {
      if (sheet.height === "collapsed") {
        sheet.to("half");
      } else if (name === tab) {
        sheet.to("collapsed");
      }
    }
    setChosen(name);
  }

  // The notebook asked for from elsewhere comes on show, unfolded.
  useNotebookAsked(() => {
    focus(false);
    setChosen("notes");
    unfoldAsked();
  });

  // A turn from the notes space to a passage of a note (jump ②) is taken once the reading space is
  // on show: the 笔记 tab comes on show, unfolded, with the note open in it, and the passage glows
  // once the reader shows the item at the link the turn went to.
  const turned = useTurn();
  useEffect(() => {
    if (turned === undefined || !reading) {
      return;
    }
    setChosen("notes");
    unfoldAsked();
    if (turned.anchors !== undefined) {
      citing.awaitOpening(turned.anchors, turned.itemId);
    }
    tookTurn(turned);
  }, [turned, reading]);

  // An item a search opens at a passage (foundopening.ts) is taken once the reading space is on
  // show: the passage glows once the reader shows the item at the link the search went to, as an
  // opened citation's does, whichever tab is on show.
  const found = useItemOpening();
  useEffect(() => {
    if (found === undefined || !reading) {
      return;
    }
    citing.awaitOpening(found.anchors, found.itemId);
    tookItemOpening(found);
  }, [found, reading]);

  // A window made narrower or wider takes the column from no reader who has the keyboard in it or in
  // a popup of it, as in a question half asked: where its other layout would have it folded, it is
  // unfolded. With nothing to show it stands as no sheet, and keeps no height for the next item.
  const inside = useRef<HTMLDivElement>(null);
  useWidthPassed(() => {
    if (!inside.current?.contains(openedFrom(document.activeElement))) {
      return;
    }
    if (!isOneColumn()) {
      column.stay();
    } else if (showing && sheet.height === "collapsed") {
      sheet.to("half");
    }
  });

  // Put away with the keyboard in it, as by Escape, or by a finger on the press, which takes no
  // keyboard, it hands it to the press that unfolds it. Where the mouse alone pressed something in
  // it, as a tab in the preview, the keys go back to scrolling the reader.
  useLayoutEffect(() => {
    const held = document.activeElement;
    if (!hidden || held === null || !inside.current?.contains(held)) {
      return;
    }
    if (held.matches(":focus-visible")) {
      document.querySelector<HTMLElement>(SIDE_FOLD_CONTROL)?.focus({ preventScroll: true });
    } else {
      keyboardToReader();
    }
  }, [hidden]);

  // What is to be told of the passage pointed at can be told nowhere else.
  const told = citing.lost ?? citing.said;
  useEffect(() => {
    if (told !== undefined && !oneColumn) {
      column.unfoldAsked();
    }
  }, [told]);

  // The model the column's work is asked of: digests, answers, and a block translated again.
  const answeringChoice = useModelChoice("answering");

  return (
    <aside
      ref={sheet.own}
      className="side"
      data-column={column.folded ? "folded" : "unfolded"}
      data-preview={preview ? "" : undefined}
      data-sheet={sheet.stands ? sheet.height : undefined}
      data-reader-tools={readerTools ? "" : undefined}
      data-comparison={comparing ? "" : undefined}
    >
      {edged && <SideEdgeControl preview={preview} />}
      <div ref={inside} className="side-in" id={SIDE_CONTENT_ID} inert={hidden}>
        {sheet.stands && (
          <SheetHandle sheet={sheet} label={readerTools ? say(READING_TOOLS) : undefined} />
        )}
        <div className="side-head sheet-bar">
          <TabRow
            className="tabs seg"
            tabs={(Object.keys(TAB_NAMES) as Tab[])
              .filter((name) => comparing || name !== "comparison")
              .map((name) => ({
                name,
                tabId: tabId(name),
                panelId: panelId(name),
                label: say(TAB_NAMES[name]),
                disabled: selected === undefined && ITEM_TABS.has(name),
              }))}
            chosen={tab}
            onChoose={setChosen}
            onPress={press}
            expanded={sheet.stands ? sheet.height !== "collapsed" : undefined}
          />
          {tab === "digest" && seat?.contents && <WorkMenu contents={seat.contents} />}
          {tab !== "comparison" && (!readerTools || tab !== "notes") && (
            <ModelMenu
              choice={answeringChoice}
              label={say(MODEL_WORDS.answering.label)}
              explanation={say(MODEL_WORDS.answering.explanation)}
            />
          )}
        </div>
        {comparing && (
          <div
            id={panelId("comparison")}
            role="tabpanel"
            aria-labelledby={tabId("comparison")}
            className="panel"
            hidden={tab !== "comparison"}
          >
            <ParagraphPanel panel={panel} />
          </div>
        )}
        <CitingNote citing={citing} />
        <div
          id={panelId("digest")}
          role="tabpanel"
          aria-labelledby={tabId("digest")}
          className="panel scrolled"
          hidden={tab !== "digest"}
        >
          {seat !== undefined ? (
            <DigestPanel
              documentId={seat.documentId}
              current={seat.documentId === seat.holding}
              work={seat.contents?.selected}
              key={seat.documentId}
              itemId={seat.itemId}
              model={answeringChoice.chosen}
              citing={citing}
            />
          ) : (
            <p className="status">{say(DIGEST_TO_COME)}</p>
          )}
        </div>
        <div
          id={panelId("chat")}
          role="tabpanel"
          aria-labelledby={tabId("chat")}
          className="panel"
          hidden={tab !== "chat"}
        >
          <ChatPanel
            model={answeringChoice.chosen}
            itemId={selected}
            seat={seat}
            scope={chosenScope}
            onScope={setChosenScope}
            shown={tab === "chat"}
            citing={citing}
            onOpen={openFromChat}
          />
        </div>
        <div
          id={panelId("notes")}
          role="tabpanel"
          aria-labelledby={tabId("notes")}
          className="panel"
          hidden={tab !== "notes"}
        >
          <NotebookPanel
            selected={selected}
            seat={seat}
            shown={tab === "notes"}
            reading={reading}
            citing={citing}
            onOpen={openAt}
          />
        </div>
      </div>
      <Announcer />
    </aside>
  );
}
