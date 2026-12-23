import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ArchiveLine, onOriginalChanged } from "./archive";
import { BLOCK_ATTRIBUTE } from "./blocks";
import { sourceLink, type ItemDocument, type ItemEntry, type PagePlace, type TimePlace } from "./client";
import { CitedBy } from "./citedby";
import type { Pointer } from "./citing";
import { FocusControl } from "./comparisonpanel";
import { DisplayControl } from "./display";
import { markedOf, openHighlight, useHighlights, useOpenedHighlight } from "./highlights";
import { useItemHead } from "./markcontrols";
import { SelectionActions } from "./selectionactions";
import { NO_MARKING, type Marking, type Selected } from "./marking";
import { placesOf, surfaceOf, timePlaces } from "./places";
import { usePdfWorks, WorkMenu } from "./pdfworks";
import { usePhoneLayers } from "./phone";
import { Clock, Player } from "./player";
import { endGlow } from "./readerglow";
import { checkAnchor, scrollerAround } from "./reader";
import { ReaderPane } from "./readerpane";
import { useModelChoice } from "./modelchoice";
import { isRereading, RevisionLines, toldOfRevision, type Revising } from "./revisions";
import { uncovered } from "./scrolling";
import { LANGUAGE_SHOWN, SettingSwitch, useSetting, type Setting } from "./setting";
import { SidePanel, useLosing } from "./side";
import { Extent } from "./statusline";
import { TabRow } from "./tabrow";
import { LINES_ATTRIBUTE } from "./transcript";
import { TRANSLATION_ATTRIBUTE, TranslationNote, translationCost } from "./translated";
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
const DISPLAY_VIEW: Words = { zh: "显示方式", en: "View" };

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

const BLOCKS_ON_SHOW = [BLOCK_ATTRIBUTE, TRANSLATION_ATTRIBUTE, LINES_ATTRIBUTE];
const MATCH_BLOCK = BLOCKS_ON_SHOW.map((attribute) => `[${attribute}]`).join(", ");
const SLIVER = 4;

type TextPlace = {
  attribute: string;
  number: string;
  offset: number;
  scrollTop: number;
};

// The first paragraph below the bar, by its block number. The same passage may be shown in a
// different element once translated, or as a group of lines in a recording's transcript.
function textPlace(panel: HTMLElement): TextPlace | undefined {
  const scrollTop = scrollerAround(panel).scrollTop;
  if (scrollTop <= 1) {
    return undefined;
  }
  const { top } = uncovered(panel);
  const block = [...panel.querySelectorAll(MATCH_BLOCK)].find((element) => {
    const box = element.getBoundingClientRect();
    return box.height > 0 && box.bottom > top + SLIVER;
  });
  const attribute = BLOCKS_ON_SHOW.find((candidate) => block?.hasAttribute(candidate));
  const number = attribute === undefined ? null : block?.getAttribute(attribute);
  return block !== undefined && attribute !== undefined && number != null
    ? { attribute, number, offset: block.getBoundingClientRect().top - top, scrollTop }
    : undefined;
}

function restoreTextPlace(panel: HTMLElement, place: TextPlace): void {
  const match = BLOCKS_ON_SHOW.map((attribute) => `[${attribute}="${place.number}"]`).join(", ");
  const visible = [...panel.querySelectorAll(match)]
    .map((element) => ({ element, box: element.getBoundingClientRect() }))
    .filter(({ box }) => box.height > 0);
  const shown = visible.find(({ element }) => element.hasAttribute(place.attribute)) ?? visible[0];
  if (shown !== undefined) {
    // If the translated paragraph is shorter, keep at least its last line uncovered.
    const target = uncovered(panel).top + Math.max(place.offset, SLIVER - shown.box.height);
    scrollerAround(panel).scrollBy({ top: shown.box.top - target, behavior: "instant" });
  }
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
  const phone = usePhoneLayers() !== undefined;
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
  const leftInText = useRef<TextPlace>(undefined);
  const beforeArchive = useRef<TextPlace>(undefined);
  // The archive link and, for recordings, the player change the height of the
  // sticky head. Keep the same line just below it, even with scroll anchoring.
  useEffect(() => onOriginalChanged((itemId, document) => {
    if (entry.id !== itemId || itemDocument.id !== document) return;
    const panel = shownPanel.current;
    if (shown?.name === "text" && panel !== null) beforeArchive.current = textPlace(panel);
  }), [entry.id, itemDocument.id, shown?.name]);
  useLayoutEffect(() => {
    if (itemDocument.archive_url) {
      setViewName("text");
      setMade(new Set(["text"]));
    }
    const place = beforeArchive.current;
    beforeArchive.current = undefined;
    if (place && shownPanel.current) restoreTextPlace(shownPanel.current, place);
  }, [itemDocument.archive_url]);
  const [figurePlace, setFigurePlace] = useState<PagePlace>();
  function showView(name: ViewName) {
    setFigurePlace(undefined);
    if (shown !== undefined && name !== shown.name && shownPanel.current !== null) {
      leftInText.current = undefined;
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
    itemDocument.id,
    shown !== undefined && shown.showsTranslation && setting !== "source",
    translationChoice.chosen,
    answeringChoice.chosen,
  );
  const [pointed, setPointed] = useState<Pointed>();
  function beforeChoosing(choice: Setting) {
    const panel = shownPanel.current;
    if (phone && shown?.name === "text" && panel !== null && choice !== setting) {
      leftInText.current = textPlace(panel);
    }
  }
  useEffect(() => {
    if (!phone) {
      return undefined;
    }
    const scrolled = () => {
      const place = leftInText.current;
      if (place !== undefined && Math.abs(window.scrollY - place.scrollTop) > 1) {
        leftInText.current = undefined;
      }
    };
    addEventListener("scroll", scrolled);
    return () => removeEventListener("scroll", scrolled);
  }, [phone]);
  useLayoutEffect(() => {
    const place = leftInText.current;
    const panel = shownPanel.current;
    if (place === undefined || panel === null) {
      return;
    }
    if (!phone || !panel.checkVisibility({ visibilityProperty: true })) {
      leftInText.current = undefined;
      return;
    }
    restoreTextPlace(panel, place);
    place.scrollTop = scrollerAround(panel).scrollTop;
  }, [phone, setting, translation.loaded, translation.blocks]);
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
  const reread = { underway: isRereading(revising), start: revising.onReadAgain };
  const { contents, action } = usePdfWorks(
    itemDocument.media_type === PDF_MEDIA_TYPE ? itemDocument.id : undefined,
  );
  const head = useItemHead(entry, itemDocument.id, phone ? reread : undefined, action);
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
      leftInText.current = undefined;
      if (view && views.some((offered) => offered.name === view)) {
        showView(view);
      }
      setFigurePlace(undefined);
      // The two commands that explicitly open the original PDF lead to a work's
      // first line. Leave the room below it for reading, even above a half sheet.
      setPointed({ anchors, workOpening: view === "pages" });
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
  const viewSwitch = views.length > 1 && shown !== undefined && (
    <TabRow
      className="views seg"
      label={phone ? say(DISPLAY_VIEW) : undefined}
      tabs={views.map((view) => ({
        name: view.name,
        tabId: viewTabId(view.name),
        panelId: made.has(view.name) ? viewPanelId(view.name) : undefined,
        label: say(view.label),
      }))}
      chosen={shown.name}
      onChoose={showView}
    />
  );
  const languageSwitch = !earlier && (
    <SettingSwitch
      setting={setting}
      onChoosing={phone ? beforeChoosing : undefined}
      onTranslationAsked={translation.ask}
    />
  );
  const citedBy = <CitedBy itemId={entry.id} />;
  return (
    <>
      <ReaderPane
        bar={
          <>
            {!phone && (
              <>
                <div className="reading-choices">
                  {viewSwitch}
                  {languageSwitch}
                </div>
                {citedBy}
              </>
            )}
            {contents && (
              <WorkMenu contents={contents} onOpen={(work) => pointer.show([work.opening], "pages")} />
            )}
            <DisplayControl
              size={size}
              models={earlier ? undefined : translationChoice}
              cost={tellsTranslation ? translationCost(translation, say) : undefined}
              reread={phone ? undefined : reread}
              setting={phone ? setting : undefined}
            >
              {phone && (
                <>
                  {viewSwitch && (
                    <div className="display-choice">
                      <span aria-hidden="true">{say(DISPLAY_VIEW)}</span>
                      {viewSwitch}
                    </div>
                  )}
                  {languageSwitch && (
                    <div className="display-choice">
                      <span aria-hidden="true">{say(LANGUAGE_SHOWN)}</span>
                      {languageSwitch}
                    </div>
                  )}
                </>
              )}
            </DisplayControl>
            {shown?.name === "pages" && setting === "both" && <FocusControl />}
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
            {phone && citedBy}
            {head.trashBar}
            {itemDocument.archive_url && (
              <ArchiveLine
                itemId={entry.id}
                document={itemDocument.id}
                address={itemDocument.archive_url}
                earlier={earlier}
              />
            )}
            <RevisionLines revising={revising} />
          </>
        }
        player={
          surface === "time" && (
            <Player
              source={sourceLink(entry.id)}
              pointed={played}
              clock={clock}
              onLength={setLength}
            />
          )
        }
      >
        <RereadingNote entry={entry} earlier={earlier} />
        {revision.kind === "earlier" && revision.line}
        {views
          .filter((view) => view === shown || made.has(view.name))
          .map((view) => (
            <div
              key={view.name}
              ref={view === shown ? shownPanel : undefined}
              id={views.length > 1 ? viewPanelId(view.name) : undefined}
              role={views.length > 1 ? "tabpanel" : undefined}
              aria-labelledby={!phone && views.length > 1 ? viewTabId(view.name) : undefined}
              aria-label={phone && views.length > 1 ? say(view.label) : undefined}
              className="view"
              hidden={view !== shown}
            >
              <view.Draw {...context} onShow={view === shown} />
            </div>
          ))}
        {!earlier && <SelectionActions itemId={entry.id} selected={selected} />}
      </ReaderPane>
      <SidePanel
        contents={contents}
        itemId={entry.id}
        documentId={itemDocument.id}
        holding={revision.kind === "earlier" ? revision.holding : itemDocument.id}
        link={link}
        pointer={pointer}
      />
    </>
  );
}
