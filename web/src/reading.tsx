import { useCallback, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { sourceLink, type ItemDocument, type ItemEntry, type PagePlace, type TimePlace } from "./client";
import { CitedBy } from "./citedby";
import type { Pointer } from "./citing";
import { DisplayControl } from "./display";
import { markedOf, openHighlight, useHighlights, useOpenedHighlight } from "./highlights";
import { useItemHead } from "./markcontrols";
import { SelectionActions } from "./selectionactions";
import { NO_MARKING, type Marking, type Selected } from "./marking";
import { placesOf, surfaceOf, timePlaces } from "./places";
import { Clock, Player } from "./player";
import { endGlow } from "./readerglow";
import { checkAnchor, scrollerAround } from "./reader";
import { ReaderPane } from "./readerpane";
import { useModelChoice } from "./modelchoice";
import { isRereading, RevisionLines, toldOfRevision, type Revising } from "./revisions";
import { SettingSwitch, useSetting } from "./setting";
import { SidePanel, useLosing } from "./side";
import { Extent } from "./statusline";
import { TabRow } from "./tabrow";
import { TranslationNote, translationCost } from "./translated";
import { useTranslation } from "./translation";
import { PDF_MEDIA_TYPE, viewsOf, type Pointed, type ViewContext, type ViewName } from "./views";
import { useWords, type Words } from "./words";

export type ReadEntry = ItemEntry & { reading: { kind: "read" } };

// Which of the item's documents the reader shows: the one the item holds now, or an earlier
// revision's, which is shown as its text alone, in the words it was written in, under a line
// that says which reading it is. The pages, the web page, the recording and the translation
// the service keeps are those of the document the item holds now, so they are not offered for
// an earlier one, and nothing can be marked in it.
export type ShownRevision =
  | { kind: "holding" }
  | { kind: "earlier"; holding: string; line: ReactNode };

const REREADING: Words = { zh: "正在重新读取这一篇。", en: "This item is being read again." };
const REREADING_ABOVE: Words = {
  zh: "正在重新读取，下面是上一次读到的内容。",
  en: "Reading again. Below is the text as it was last read.",
};
const REREADING_FAILED: Words = { zh: "重新读取失败。", en: "Reading again failed." };
const REREADING_FAILED_ABOVE: Words = {
  zh: "重新读取失败，下面是上一次读到的内容。",
  en: "Reading again failed. Below is the text as it was last read.",
};
// Why it failed follows the sentence: in Chinese straight after its full stop, in English after
// a space.
const REASON: Words = { zh: "原因：", en: " Reason: " };

// What the latest attempt to read an item again has come to, above the document that is kept,
// or above an earlier revision, which is not what the last reading gave.
function RereadingNote({ entry, earlier }: { entry: ReadEntry; earlier: boolean }) {
  const say = useWords();
  const attempt = entry.reading.attempt;
  switch (attempt.kind) {
    case "underway":
      return <p className="rereading">{say(earlier ? REREADING : REREADING_ABOVE)}</p>;
    case "failed":
      return (
        <p className="rereading failed">
          {say(earlier ? REREADING_FAILED : REREADING_FAILED_ABOVE)}
          {say(REASON)}
          {attempt.reason}
        </p>
      );
    case "settled":
      return null;
  }
}

// The ids of a view's tab and of the panel it is drawn in.
function viewTabId(name: ViewName): string {
  return `view-tab-${name}`;
}

function viewPanelId(name: ViewName): string {
  return `view-panel-${name}`;
}

// An item that has been read: its source in the reader, and beside it what infonium wrote
// about it. A passage is shown through the pointer the reader hands the column, which says
// itself when the passage cannot be found. The reader offers the views its source has, draws
// each, and shows one; the translation is asked for only while a view that shows it is on show
// with a translation set. Its head marks the item and moves it to the trash, and says so of one
// there. The link is the one the reader was opened by.
export function ReadItem({
  entry,
  itemDocument,
  revision,
  link,
  revising,
}: {
  entry: ReadEntry;
  itemDocument: ItemDocument;
  revision: ShownRevision;
  link: string;
  revising: Revising;
}) {
  const say = useWords();
  const earlier = revision.kind === "earlier";
  const surface = earlier || itemDocument.archive_url ? "flow" : surfaceOf(itemDocument.blocks);
  const views = viewsOf(itemDocument).filter((view) => !earlier || view.name === "text");
  const [viewName, setViewName] = useState(views[0]?.name);
  const shown = views.find((view) => view.name === viewName) ?? views[0];
  // A view is made the first time it is on show, and kept from then on, so that what it
  // loads is loaded only for a reader who looks at it, and only once.
  const [made, setMade] = useState<ReadonlySet<ViewName>>(
    () => new Set(shown === undefined ? [] : [shown.name]),
  );
  // The views share what scrolls the reader, so each keeps its own place: how far the reader had
  // scrolled it, read before it is hidden.
  const shownPanel = useRef<HTMLDivElement>(null);
  const leftAt = useRef(new Map<ViewName, number>());
  const [figurePlace, setFigurePlace] = useState<PagePlace>();
  function showView(name: ViewName) {
    setFigurePlace(undefined);
    if (shown !== undefined && name !== shown.name && shownPanel.current !== null) {
      leftAt.current.set(shown.name, scrollerAround(shownPanel.current).scrollTop);
    }
    setViewName(name);
    setMade((before) => (before.has(name) ? before : new Set(before).add(name)));
  }
  const chosenSetting = useSetting(entry.id);
  const setting = earlier ? "source" : chosenSetting;
  const translationChoice = useModelChoice("translation");
  const answeringChoice = useModelChoice("answering");
  const translation = useTranslation(
    entry.id,
    shown !== undefined && shown.showsTranslation && setting !== "source",
    translationChoice.chosen,
    answeringChoice.chosen,
  );
  const [pointed, setPointed] = useState<Pointed>();
  // A view shown again comes back where it was left. Where a passage is pointed at, the view
  // brings the passage into view itself instead; a view's first showing leaves the reader be.
  useLayoutEffect(() => {
    const place = shown === undefined ? undefined : leftAt.current.get(shown.name);
    if (place !== undefined && pointed === undefined && shownPanel.current !== null) {
      scrollerAround(shownPanel.current).scrollTop = place;
    }
  }, [shown?.name]);
  const [played, setPlayed] = useState<TimePlace[]>([]);
  const [clock] = useState(() => new Clock());
  const [length, setLength] = useState<number>();
  const [pages, setPages] = useState<number>();
  const lose = useLosing();
  const head = useItemHead(entry, itemDocument.id);
  const playFrom = useCallback((place: TimePlace) => setPlayed([place]), []);

  // The reader's highlights that stand in this document, for every view to draw, and the
  // passage last selected in a view, on which the actions are offered.
  const highlights = useHighlights(entry.id, earlier ? undefined : itemDocument.id);
  const opened = useOpenedHighlight();
  const [selected, setSelected] = useState<Selected>();
  const marking = useMemo<Marking>(
    () =>
      earlier
        ? NO_MARKING
        : {
            marked: highlights.state === "ready" ? markedOf(highlights.value) : [],
            opened: opened?.itemId === entry.id ? opened.highlightId : undefined,
            onSelect: setSelected,
            onPress: (highlightId) =>
              openHighlight({ itemId: entry.id, highlightId, commenting: false }),
          },
    [earlier, highlights, opened, entry.id],
  );

  const pointer: Pointer = {
    show(anchors, view) {
      // Refuses at once a passage that the document does not hold. Each view works out where
      // the passage lies in what it shows, and brings it into view there; the recording,
      // which is not a view, plays from it.
      anchors.forEach((anchor) => checkAnchor(itemDocument, anchor));
      if (view && views.some((offered) => offered.name === view)) {
        showView(view);
      }
      setFigurePlace(undefined);
      setPointed({ anchors });
      setPlayed(timePlaces(anchors.flatMap((anchor) => placesOf(itemDocument.blocks, anchor))));
    },
    hide() {
      endGlow();
      setPointed(undefined);
    },
  };

  const context: Omit<ViewContext, "onShow"> = {
    entry,
    itemDocument,
    earlier,
    setting,
    translation,
    pointed,
    marking,
    figurePlace,
    onShowFigure(place) {
      setPointed(undefined);
      showView("pages");
      setFigurePlace(place);
    },
    playing: surface === "time" ? { clock, played, onPlay: playFrom } : undefined,
    onLost: lose,
    onCounted: setPages,
  };
  const size = shown?.size;
  const tellsTranslation =
    setting !== "source" && shown?.showsTranslation === true && translation.loaded !== undefined;
  // What the status line tells, if anything: how the translation on show stands, and which of the
  // item's revisions is on show.
  const revisionTold = toldOfRevision(revising, say);
  const told =
    tellsTranslation || revisionTold !== undefined ? (
      <>
        {tellsTranslation && <TranslationNote translation={translation} />}
        {revisionTold}
      </>
    ) : undefined;
  return (
    <>
      <ReaderPane
        bar={
          <>
            <div className="reading-choices">
              {views.length > 1 && shown !== undefined && (
                <TabRow
                  className="views seg"
                  tabs={views.map((view) => ({
                    name: view.name,
                    tabId: viewTabId(view.name),
                    panelId: made.has(view.name) ? viewPanelId(view.name) : undefined,
                    label: say(view.label),
                  }))}
                  chosen={shown.name}
                  onChoose={showView}
                />
              )}
              {!earlier && (
                <SettingSwitch setting={setting} onTranslationAsked={translation.ask} />
              )}
            </div>
            <CitedBy itemId={entry.id} />
            <DisplayControl
              size={size}
              models={earlier ? undefined : translationChoice}
              cost={tellsTranslation ? translationCost(translation, say) : undefined}
              rereading={isRereading(revising)}
              onReadAgain={revising.onReadAgain}
            />
            {head.controls}
          </>
        }
        told={told}
        extent={
          <Extent
            entry={entry}
            blocks={itemDocument.blocks}
            pages={pages}
            length={length}
            size={size}
          />
        }
        underBar={
          <>
            {head.trashBar}
            {itemDocument.archive_url && (
              <a href={itemDocument.archive_url} target="_blank" rel="noreferrer">
                {say({ zh: "在 Wayback 查看已释放的原件", en: "Open the released original in Wayback" })}
              </a>
            )}
            <RevisionLines revising={revising} />
            {surface === "time" && (
              <Player
                source={sourceLink(entry.id)}
                pointed={played}
                clock={clock}
                onLength={setLength}
              />
            )}
          </>
        }
      >
        <RereadingNote entry={entry} earlier={earlier} />
        {revision.kind === "earlier" && revision.line}
        {views
          .filter((view) => made.has(view.name))
          .map((view) => (
            <div
              key={view.name}
              ref={view === shown ? shownPanel : undefined}
              id={views.length > 1 ? viewPanelId(view.name) : undefined}
              role={views.length > 1 ? "tabpanel" : undefined}
              aria-labelledby={views.length > 1 ? viewTabId(view.name) : undefined}
              className="view"
              hidden={view !== shown}
            >
              <view.Draw {...context} onShow={view === shown} />
            </div>
          ))}
        {!earlier && <SelectionActions itemId={entry.id} selected={selected} />}
      </ReaderPane>
      <SidePanel
        pdf={itemDocument.media_type === PDF_MEDIA_TYPE}
        itemId={entry.id}
        documentId={itemDocument.id}
        holding={revision.kind === "earlier" ? revision.holding : itemDocument.id}
        link={link}
        pointer={pointer}
      />
    </>
  );
}
