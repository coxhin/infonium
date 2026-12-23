import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef } from "react";
import type { Anchor, Anchors, ItemDocument, ItemEntry, PagePlace, TimePlace } from "./client";
import { ArticleTitle, BLOCK_ATTRIBUTE, SourceBlock } from "./blocks";
import { unitOffset, unitOffsets } from "./blocktext";
import { useWatching } from "./comingin";
import { originLabel } from "./entry";
import type { Marking } from "./marking";
import type { Clock } from "./player";
import { endGlow, glowOver } from "./readerglow";
import { useStandingTold } from "./placekeeping";
import { inView, scrollerOf, scrolls, uncovered } from "./scrolling";
import { standingInText } from "./standing";
import { translatedStretch } from "./sentences";
import type { Setting } from "./setting";
import { SpeakerLabel, SpeakerNames, speakerFrom, useSpeakers } from "./speakers";
import { useTextMarks } from "./textmarks";
import { useSelectionHandedOver, type TextOnShow } from "./textselection";
import { rangeIn, rangesThrough, textOf } from "./textpieces";
import { Transcript, LINES_ATTRIBUTE } from "./transcript";
import {
  POINTED_CLASS,
  Row,
  TranslationLanguage,
  SEGMENT_CLASS,
  SEGMENT_GAP,
  TRANSLATION_ATTRIBUTE,
  Watched,
} from "./translated";
import type { TranslationState } from "./translation";
import { useWords, wordsNow, type Words } from "./words";
import { useReaderZoomInput, useZoom } from "./zoom";

const DOCUMENT_ATTRIBUTE = "data-document";
const SHOW_FIGURE: Words<(page: number) => string> = {
  zh: (page) => `在原件第 ${page} 页查看此图`,
  en: (page) => `Show this picture on page ${page} of the original`,
};
const NONE_LEFT_OUT: ReadonlySet<number> = new Set();
const NONE_POINTED: ReadonlyMap<number, Anchor> = new Map();
// Why a citation cannot be shown, said as it is refused.
const NOT_ON_SHOW: Words = {
  zh: "这段引文所在的原文不在当前页面上",
  en: "The source of this citation is not on this page.",
};
const CHANGED: Words = {
  zh: "原文已经变化，找不到这段引文",
  en: "The source has changed, and this citation is no longer in it.",
};

// What the text view of a recording needs to show its transcript as lines that follow the
// playing: the clock of the player, the stretches last played from, and a way to play.
export type Playing = {
  clock: Clock;
  played: TimePlace[];
  onPlay: (place: TimePlace) => void;
};

// The text of a document, in the words the setting asks for, with the reader's highlights
// drawn over it. A recording's transcript is shown as lines once a translation is on show; in
// its source alone it is the text it always was.
export function Reader({
  entry,
  title,
  itemDocument,
  earlier,
  setting,
  translation,
  pointed,
  marking,
  playing,
  onShow,
  onShowFigure,
}: {
  entry: ItemEntry;
  title: string;
  itemDocument: ItemDocument;
  // Whether the document is an earlier reading of the item, whose speakers keep their names.
  earlier: boolean;
  setting: Setting;
  translation: TranslationState;
  pointed: Anchors | undefined;
  marking: Marking;
  playing: Playing | undefined;
  onShow: boolean;
  onShowFigure: (place: PagePlace) => void;
}) {
  const say = useWords();
  const blocks = itemDocument.blocks;
  const [speakers, named] = useSpeakers(itemDocument);
  const asLines = playing !== undefined && setting !== "source";
  // The anchors of the passage pointed at in this document, by block, so that each row is
  // given its own and the others are not drawn again.
  const pointedHere = useMemo(
    () =>
      pointed === undefined
        ? NONE_POINTED
        : new Map(
            pointed
              .filter((anchor) => anchor.document_id === itemDocument.id)
              .map((anchor) => [anchor.block_number, anchor] as const),
          ),
    [pointed, itemDocument.id],
  );
  // The blocks a translation that stopped has left in their source: those the service says it
  // translates that have no translation.
  const leftOut = useMemo(() => {
    const loaded = translation.loaded;
    if (loaded?.state !== "ready" || loaded.value.progress.kind !== "stopped") {
      return NONE_LEFT_OUT;
    }
    return new Set(
      loaded.value.blocks_to_translate.filter((number) => !translation.blocks.has(number)),
    );
  }, [translation.loaded, translation.blocks]);
  const translations = setting === "source" ? undefined : translation.blocks;
  // What is on show is made anew, and the highlights drawn again, when a translation that stops
  // leaves blocks in their source as well: such a block is drawn anew, in a frame of its own,
  // and the words the highlights were drawn over leave the page.
  const show = useMemo<TextOnShow>(
    () => ({
      documentId: itemDocument.id,
      blocks,
      translations: translations ?? new Map(),
      setting,
      asLines,
    }),
    [itemDocument.id, blocks, translations, setting, asLines, leftOut],
  );
  const article = useRef<HTMLElement>(null);
  useStandingTold(onShow, () => {
    const text = article.current;
    return text === null
      ? undefined
      : standingInText(text, uncovered(text).top, scrollerAround(text));
  });
  const watched = useWatching(onShow);
  useSelectionHandedOver(article, show, marking, onShow);
  const pressed = useTextMarks(article, show, marking);
  // The text is zoomed as a whole, by the control under Aa in the reader's bar, or by a pinch or
  // the wheel with Ctrl held over it; the browser keeps the words at the top where they were.
  const zoom = useZoom("text");
  useReaderZoomInput(article, "text", undefined);
  // The passage glowing in this document goes when the document leaves the page. React runs
  // this before the effects of a reader that takes its place, so the passage that reader is
  // opened for glows.
  useEffect(() => endGlow, []);
  return (
    <article
      ref={article}
      className={entry.media === "web" && setting === "source" ? "reader reader-source" : "reader"}
      style={{ zoom }}
      onClickCapture={pressed}
      {...{ [DOCUMENT_ATTRIBUTE]: itemDocument.id }}
    >
      <header>
        {entry.origin.kind === "upload" ? (
          <span>{originLabel(entry.origin)}</span>
        ) : (
          <a href={entry.origin.url} target="_blank" rel="noreferrer noopener">
            {originLabel(entry.origin)} ↗
          </a>
        )}
        {blocks[0]?.kind !== "heading" && (
          <h1>
            <ArticleTitle text={title} />
          </h1>
        )}
      </header>
      {!earlier && (
        <SpeakerNames documentId={itemDocument.id} speakers={speakers} onNamed={named} />
      )}
      <TranslationLanguage value={translation.lang}>
        {asLines ? (
          <>
            {/* The source blocks stay in the page, out of sight, so that citations resolve. */}
            {blocks.map((block, number) => (
              <SourceBlock
                key={number}
                block={block}
                documentId={itemDocument.id}
                number={number}
                hidden
              />
            ))}
            <Transcript
              documentId={itemDocument.id}
              blocks={blocks}
              speakers={speakers}
              translations={translation.blocks}
              setting={setting}
              again={translation.again}
              pointed={pointedHere}
              played={playing.played}
              leftOut={leftOut}
              clock={playing.clock}
              onAgain={translation.translateAgain}
              onPlay={playing.onPlay}
            />
          </>
        ) : (
          <Watched value={watched}>
            {blocks.map((block, number) => (
              <Fragment key={number}>
                <SpeakerLabel name={speakerFrom(blocks, number, speakers, say)} />
                <Row
                  block={block}
                  documentId={itemDocument.id}
                  number={number}
                  setting={setting}
                  translated={translations?.get(number)}
                  again={translation.again.get(number)}
                  pointed={pointedHere.get(number)}
                  onAgain={translation.translateAgain}
                  missing={leftOut.has(number)}
                />
                {!earlier && !itemDocument.archive_url && block.kind === "figure" && block.text === "" &&
                  block.places.map((place) =>
                    place.kind === "page" ? (
                      <button
                        key={place.page}
                        type="button"
                        className="quiet"
                        onClick={() => onShowFigure(place)}
                      >
                        {say(SHOW_FIGURE)(place.page + 1)}
                      </button>
                    ) : null,
                  )}
              </Fragment>
            ))}
          </Watched>
        )}
      </TranslationLanguage>
    </article>
  );
}

// Puts the passage in the middle of everything around it that has room to scroll, innermost
// first: a table that scrolls sideways, then the column that holds the reader. What is held over
// the head and the foot of what scrolls, as the reader's own head and its status line, is no room
// to put the passage in. A passage larger than the room is put at its start.
function bringIntoRoom(passage: Range): void {
  const start = passage.startContainer.parentElement;
  for (let ancestor = start; ancestor !== null; ancestor = ancestor.parentElement) {
    const isPage = ancestor === document.scrollingElement;
    const style = getComputedStyle(ancestor);
    const place = passage.getBoundingClientRect();
    if (
      start !== null &&
      (isPage || scrolls(style.overflowY)) &&
      ancestor.scrollHeight > ancestor.clientHeight
    ) {
      const { top, foot } = uncovered(start, isPage ? null : ancestor);
      ancestor.scrollBy({ top: place.top - top - Math.max(0, (foot - top - place.height) / 2) });
    }
    if ((isPage || scrolls(style.overflowX)) && ancestor.scrollWidth > ancestor.clientWidth) {
      const left = isPage ? 0 : ancestor.getBoundingClientRect().left;
      const margin = Math.max(0, (ancestor.clientWidth - place.width) / 2);
      ancestor.scrollBy({ left: place.left - left - margin });
    }
  }
}

// Brings the passage into view. The jump is instant: an animated scroll aims at where the passage
// was when it started, and misses once images on the way load and push the passage down. In one
// column the head of the reader covers the passage only once the page has come to the reader, so
// the passage is put in its room again once it is there.
function bringIntoView(passage: Range): void {
  bringIntoRoom(passage);
  bringIntoRoom(passage);
}

function blockElementOf(anchor: Anchor): Element {
  const blockElement = document.querySelector(
    `[${DOCUMENT_ATTRIBUTE}="${anchor.document_id}"] [${BLOCK_ATTRIBUTE}="${anchor.block_number}"]`,
  );
  if (blockElement === null) {
    throw new Error(wordsNow(NOT_ON_SHOW));
  }
  return blockElement;
}

// Refuses an anchor that does not point into the document on show, or whose range no longer
// holds the quoted text, against the document itself: the text view, where the passage is
// highlighted, may not have been drawn yet.
export function checkAnchor(itemDocument: ItemDocument, anchor: Anchor): void {
  if (anchor.document_id !== itemDocument.id) {
    throw new Error(wordsNow(NOT_ON_SHOW));
  }
  const text = itemDocument.blocks[anchor.block_number]?.text;
  if (text === undefined) {
    throw new Error(wordsNow(CHANGED));
  }
  const offsets = unitOffsets(text);
  if (anchor.end >= offsets.length || anchor.start > anchor.end) {
    throw new Error(wordsNow(CHANGED));
  }
  const quoted = text.slice(unitOffset(offsets, anchor.start), unitOffset(offsets, anchor.end));
  if (quoted !== anchor.quote) {
    throw new Error(wordsNow(CHANGED));
  }
}

// The range of the page that shows an anchor's passage in its source block, and a refusal when
// the page does not hold the document the anchor points into or when the text there is no
// longer the quoted text.
function rangeOfAnchor(anchor: Anchor): Range {
  const blockElement = blockElementOf(anchor);
  const text = textOf(blockElement);
  const offsets = unitOffsets(text);
  const start = unitOffset(offsets, anchor.start);
  const end = unitOffset(offsets, anchor.end);
  // The range may hold a formula's drawing as well, so the quote is checked against the text.
  if (text.slice(start, end) !== anchor.quote) {
    throw new Error(wordsNow(CHANGED));
  }
  return rangeIn(blockElement, start, end);
}

// The ranges of the page that show the translation of an anchor's passage, where the block's
// translation is on show: the sentences of the translation that stand for the sentences the
// passage runs through in the source, since a translation is given whole for its block.
function translatedRanges(anchor: Anchor, source: string): Range[] {
  const translation = document.querySelector(
    `[${DOCUMENT_ATTRIBUTE}="${anchor.document_id}"] [${TRANSLATION_ATTRIBUTE}="${anchor.block_number}"]`,
  );
  if (translation === null || !translation.checkVisibility()) {
    return [];
  }
  // A table's cells hold no element of their own around each segment: the table holds the
  // translation's text whole, its cells' separators among it.
  const segments = [...translation.querySelectorAll(`.${SEGMENT_CLASS}`)];
  const table = translation.querySelector("table");
  const parts = segments.length > 0 ? segments : table === null ? [] : [table];
  const text = parts.map(textOf).join(SEGMENT_GAP);
  return rangesThrough(parts, SEGMENT_GAP, translatedStretch(source, text, anchor));
}

// Makes a passage glow where it is on show, and brings into view where its start is: in its
// source blocks where they are on show, and where only a block's translation is, in the
// sentences of the translation that stand for the passage. Where neither is, as where a
// recording's lines are on show, the parts marked as pointed at glow whole. Every anchor is
// checked against the source first, so that a passage whose quoted text is no longer there is
// refused. A passage shown again where it is already is not brought into view.
export function showPassage(anchors: Anchors, bring = true): void {
  const sources = anchors.map((anchor) => ({ anchor, range: rangeOfAnchor(anchor) }));
  const shown = sources.flatMap(({ anchor, range }) => {
    const blockElement = blockElementOf(anchor);
    return blockElement.checkVisibility()
      ? [range]
      : translatedRanges(anchor, textOf(blockElement));
  });
  const glowing =
    shown.length > 0
      ? shown
      : anchors.flatMap((anchor) =>
          [...document.querySelectorAll(pointedSelector(anchor))].map(contentsOf),
        );
  glowOver(glowing);
  const first = glowing[0];
  if (bring && first !== undefined) {
    bringIntoView(first);
  }
}

function contentsOf(element: Element): Range {
  const range = document.createRange();
  range.selectNodeContents(element);
  return range;
}

// The parts of a block's translation or of its lines marked as pointed at.
function pointedSelector(anchor: Anchor): string {
  return `[${DOCUMENT_ATTRIBUTE}="${anchor.document_id}"] :is([${TRANSLATION_ATTRIBUTE}="${anchor.block_number}"], [${LINES_ATTRIBUTE}="${anchor.block_number}"]) .${POINTED_CLASS}`;
}

function pointedTranslationOf(anchor: Anchor): Element | null {
  return document.querySelector(pointedSelector(anchor));
}

// Where a passage is on show: its source block, where that is on show, or else the parts of
// the block's translation or lines that are marked as pointed at.
function passageOnShow(anchor: Anchor): Element | null {
  const blockElement = document.querySelector(
    `[${DOCUMENT_ATTRIBUTE}="${anchor.document_id}"] [${BLOCK_ATTRIBUTE}="${anchor.block_number}"]`,
  );
  if (blockElement === null) {
    return null;
  }
  return blockElement.checkVisibility() ? blockElement : pointedTranslationOf(anchor);
}

// Where a passage pointed at should stand in the window, and the scroller and its scroll
// position when that was last settled. The browser's own anchoring of the scroll is turned off
// in that scroller for as long as the passage is kept, so that every scroll there is the
// reader's or this keeping's own.
type Kept = {
  anchor: Anchor;
  setting: Setting;
  top: number;
  height: number;
  scroller: Element;
  position: number;
};

const OVERFLOW_ANCHOR = "overflow-anchor";
const NO_SCROLL_ANCHORING = "none";

// What scrolls an element: the nearest element around it that scrolls, or else the window.
export function scrollerAround(element: Element): Element {
  return scrollerOf(element) ?? document.scrollingElement ?? document.documentElement;
}

function viewOfScroller(scroller: Element): DOMRect {
  return scroller === document.scrollingElement
    ? new DOMRect(0, 0, innerWidth, innerHeight)
    : scroller.getBoundingClientRect();
}

// Keeps a passage that is pointed at where it stands on show while what lies around it
// changes: a translation that arrives in the passage's block or in blocks above it, or a
// picture above it that loads, moves it, and the view is moved back by as much. Only a passage
// in view, in a view that is on show, is kept; once the reader scrolls it out of view it is
// left, and the browser anchors the scroll as it would. The result is to be called once the
// passage has been brought into view.
export function usePassageKept(
  anchor: Anchor | undefined,
  onShow: boolean,
  setting: Setting,
): () => void {
  const kept = useRef<Kept>(undefined);

  const release = useCallback(() => {
    const scroller = kept.current?.scroller;
    if (scroller instanceof HTMLElement) {
      scroller.style.removeProperty(OVERFLOW_ANCHOR);
    }
    kept.current = undefined;
  }, []);

  const remember = useCallback(() => {
    const element = anchor !== undefined && onShow ? passageOnShow(anchor) : null;
    if (anchor === undefined || element === null || !inView(element)) {
      release();
      return;
    }
    const scroller = scrollerAround(element);
    if (kept.current !== undefined && kept.current.scroller !== scroller) {
      release();
    }
    if (scroller instanceof HTMLElement) {
      scroller.style.setProperty(OVERFLOW_ANCHOR, NO_SCROLL_ANCHORING);
    }
    const place = element.getBoundingClientRect();
    kept.current = {
      anchor,
      setting,
      top: place.top,
      height: place.height,
      scroller,
      position: scroller.scrollTop,
    };
  }, [anchor, onShow, setting, release]);

  // Puts the passage back where it should stand, after what lies above it has changed.
  const keep = useCallback(() => {
    const before = kept.current;
    const element = anchor !== undefined && onShow ? passageOnShow(anchor) : null;
    const same = before !== undefined && before.anchor === anchor && before.setting === setting;
    if (same && element !== null) {
      const shift = element.getBoundingClientRect().top - before.top;
      if (Math.abs(shift) >= 1) {
        before.scroller.scrollBy({ top: shift });
      }
    }
    remember();
  }, [anchor, onShow, setting, remember]);

  // A scroll moves where the passage stands by as much as it scrolls, without measuring the
  // passage, which may have moved for other reasons that are not settled yet.
  const scrolled = useCallback(() => {
    const before = kept.current;
    if (before === undefined) {
      return;
    }
    const position = before.scroller.scrollTop;
    const top = before.top - (position - before.position);
    const view = viewOfScroller(before.scroller);
    if (top + before.height <= view.top || top >= view.bottom) {
      release();
    } else {
      kept.current = { ...before, top, position };
    }
  }, [release]);

  // After every drawing of the view, and whenever the document's height changes without one.
  useLayoutEffect(keep);
  useEffect(() => {
    const article =
      anchor === undefined
        ? null
        : document.querySelector(`[${DOCUMENT_ATTRIBUTE}="${anchor.document_id}"]`);
    if (article === null) {
      return;
    }
    const resized = new ResizeObserver(keep);
    resized.observe(article);
    addEventListener("scroll", scrolled, { capture: true, passive: true });
    return () => {
      resized.disconnect();
      removeEventListener("scroll", scrolled, { capture: true });
    };
  }, [anchor, keep, scrolled]);
  useEffect(() => release, [release]);

  return remember;
}
