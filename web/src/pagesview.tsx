import { useCallback, useLayoutEffect, useMemo, useRef, useState } from "react";
import { layoutOf, placedOf, translatedText, writtenUnspaced, type AreaText } from "./areas";
import { useArrivalPosition } from "./arrival";
import { sourceLink, type PagePlace, type TranslatedBlock } from "./client";
import { useWatching } from "./comingin";
import { paragraphOf, type Paragraph } from "./comparisontext";
import { NO_MARKING } from "./marking";
import { PageViewer, type PageMarks } from "./pages";
import { PageText } from "./pagelines";
import type { PageLink } from "./pagelinks";
import { placedPieces, type Glow, type TranslatedGlow } from "./pageglow";
import { markedBlocksOf, pageMarksOf } from "./pagemarking";
import { pagePlaces, placesOf } from "./places";
import { pageTextsOf } from "./pagetexts";
import { translatedStretch } from "./sentences";
import { SEGMENT_GAP } from "./translated";
import { Arriving } from "./translatedflow";
import { linkedAreas, sourceLinksOn, type SourceLink } from "./translatedlinks";
import type { Pointed, ViewContext } from "./views";
import { useWords, type Words } from "./words";

const NO_PAGES: PagePlace[] = [];
const NO_LINKS: ReadonlyMap<number, PageLink[]> = new Map();
const NO_BLOCKS: ReadonlyMap<number, TranslatedBlock> = new Map();
const TABLES_UNTRANSLATED: Words = {
  zh: "页面上的表格仍是原文；表格的译文在「文本」里。",
  en: "Tables on the pages are left in the source; their translation is in “Text”.",
};

// Where each block's translation is set is worked out once for each translation of it.
const placedKept = new WeakMap<TranslatedBlock, AreaText[]>();

// Each act of pointing is numbered, so that its passage glows anew.
const pointings = new WeakMap<Pointed, number>();
let pointingCount = 0;

function numberOf(pointed: Pointed): number {
  let number = pointings.get(pointed);
  if (number === undefined) {
    pointingCount += 1;
    number = pointingCount;
    pointings.set(pointed, number);
  }
  return number;
}

// A PDF as its pages. With a translation on show, each translated block is set over the lines
// it stands for, and in 对照 the source stands beside each page, or by paragraph where
// there is no room for two. The reader's highlights are drawn on the lines they cover, and the
// reader selects by dragging over the lines. A passage pointed at is turned to and glows for a
// moment: its words above it all, and the sentences of the translation that stand for them.
// The pages open where the reader stood in the file as it arrived, if they did.
export function PagesView({
  entry,
  itemDocument,
  setting,
  translation,
  pointed,
  marking,
  onShow,
  onCounted,
  figurePlace,
}: ViewContext) {
  const say = useWords();
  // A document's text and its places never change under its id: a reading that settles into
  // the document on show gives at most its figures the pictures they lacked, which the pages do
  // not draw. So what the pages are worked out from is the blocks the document first came with,
  // and such a reading neither works it out anew nor turns the pages to a passage again.
  const blocks = useMemo(() => itemDocument.blocks, [itemDocument.id]);
  // Worked out anew at every act of pointing, so that the pages turn to the same boxes again.
  const boxes = useMemo(() => {
    if (pointed !== undefined) {
      return pointed.anchors.flatMap((anchor) => pagePlaces(placesOf(blocks, anchor)));
    }
    return figurePlace === undefined ? NO_PAGES : [figurePlace];
  }, [pointed, blocks, figurePlace]);
  const layout = useMemo(() => layoutOf(blocks), [blocks]);
  const text = useMemo(() => new PageText(blocks), [blocks]);
  const marks = useMemo<PageMarks>(() => {
    const onPages = pageMarksOf(text, marking.marked, marking.opened);
    return {
      text,
      onPages,
      blocks: markedBlocksOf(marking.marked, marking.opened),
      selecting:
        marking === NO_MARKING
          ? undefined
          : {
              text,
              documentId: itemDocument.id,
              marked: marking.marked,
              pageMarks: onPages,
              onSelect: marking.onSelect,
              onPress: marking.onPress,
            },
    };
  }, [text, marking, itemDocument.id]);
  const shown = setting !== "source";
  // Whether a block's translation comes onto the pages in the drawing an area is first drawn in:
  // one that was not over them when this view was drawn before, or was another, while they are
  // watched. An area asks as it is first drawn, before this view's own effects of that drawing
  // run; one first drawn later, as its page comes near or the view comes back, finds its block's
  // translation there already.
  const watched = useWatching(onShow);
  const overThePages = shown ? translation.blocks : NO_BLOCKS;
  const drawnBefore = useRef(overThePages);
  useLayoutEffect(() => {
    drawnBefore.current = overThePages;
  });
  const arriving = useCallback(
    (blockNumber: number) =>
      watched.current && overThePages.get(blockNumber) !== drawnBefore.current.get(blockNumber),
    [overThePages],
  );
  // The links of the pages read so far, by page, and by the block whose words each lies over:
  // a translation set over the pages carries those it can.
  const [pageLinks, setPageLinks] = useState(NO_LINKS);
  const linksRead = useCallback(
    (page: number, links: PageLink[]) =>
      setPageLinks((before) =>
        before.get(page) === links ? before : new Map(before).set(page, links),
      ),
    [],
  );
  const sourceLinks = useMemo(() => {
    const byBlock = new Map<number, SourceLink[]>();
    pageLinks.forEach((links, page) => {
      sourceLinksOn(text, page, links).forEach((found, blockNumber) => {
        byBlock.set(blockNumber, [...(byBlock.get(blockNumber) ?? []), ...found]);
      });
    });
    return byBlock;
  }, [text, pageLinks]);
  const overlays = useMemo(() => {
    if (!shown) {
      return undefined;
    }
    const onPages = new Map<number, AreaText[]>();
    translation.blocks.forEach((translated, blockNumber) => {
      const block = blocks[blockNumber];
      if (block === undefined) {
        return;
      }
      let placed = placedKept.get(translated);
      if (placed === undefined) {
        placed = placedOf(block, blockNumber, translated, layout, SEGMENT_GAP);
        placedKept.set(translated, placed);
      }
      const linked = linkedAreas(
        placed,
        block.text,
        translated,
        sourceLinks.get(blockNumber),
        SEGMENT_GAP,
      );
      for (const text of linked) {
        const onPage = onPages.get(text.area.page) ?? [];
        onPage.push(text);
        onPages.set(text.area.page, onPage);
      }
    });
    // Whether the translation is written without spaces between words tells the leadings its
    // pages may take.
    const unspaced = writtenUnspaced(
      [...translation.blocks.values()].map((block) => translatedText(block, SEGMENT_GAP).text),
    );
    return pageTextsOf(onPages, layout, unspaced, translation.lang);
  }, [shown, translation.blocks, translation.lang, blocks, layout, sourceLinks]);
  // The passage pointed at, as it glows: its words on the source's lines, and where a
  // translation is on show, the sentences of each block's translation that stand for them.
  const glow = useMemo<Glow | undefined>(() => {
    if (pointed === undefined) {
      return undefined;
    }
    const translated: TranslatedGlow[] = [];
    for (const anchor of overlays === undefined ? [] : pointed.anchors) {
      const block = blocks[anchor.block_number];
      const translatedBlock = translation.blocks.get(anchor.block_number);
      const areas = translatedBlock === undefined ? undefined : placedKept.get(translatedBlock);
      if (block !== undefined && translatedBlock !== undefined && areas !== undefined) {
        const whole = translatedText(translatedBlock, SEGMENT_GAP).text;
        translated.push({
          blockNumber: anchor.block_number,
          stretch: translatedStretch(block.text, whole, anchor),
          pieces: placedPieces(whole, areas),
        });
      }
    }
    return {
      key: numberOf(pointed),
      spans: pointed.anchors.map((anchor) => ({
        blockNumber: anchor.block_number,
        start: anchor.start,
        end: anchor.end,
      })),
      translated,
    };
  }, [pointed, overlays, blocks, translation.blocks]);
  // Only translated blocks actually drawn on the paper participate in navigation.
  // Reading order comes from the document, independent of network completion order.
  const comparison = useMemo(() => {
    if (setting !== "both" || overlays === undefined) {
      return undefined;
    }
    const paragraphs = new Map<number, Paragraph>();
    blocks.forEach((block, number) => {
      const translated = translation.blocks.get(number);
      if (translated !== undefined) {
        const paragraph = paragraphOf(number, block, translated, placedKept.get(translated) ?? []);
        if (paragraph !== undefined) {
          paragraphs.set(number, paragraph);
        }
      }
    });
    return paragraphs;
  }, [setting, overlays, blocks, translation.blocks]);
  const hasTables = blocks.some((block) => block.kind === "table");
  const opening = useArrivalPosition(entry.id);
  return (
    <>
      {shown && hasTables && (
        <p className="pages-note">{say(TABLES_UNTRANSLATED)}</p>
      )}
      <Arriving value={arriving}>
        <PageViewer
          source={sourceLink(entry.id)}
          pointed={boxes}
          workOpening={pointed?.workOpening}
          glow={glow}
          inView={onShow}
          overlays={overlays}
          comparison={comparison}
          marks={marks}
          opening={opening}
          onTurned={undefined}
          onLinks={shown ? linksRead : undefined}
          onCounted={onCounted}
        />
      </Arriving>
    </>
  );
}
