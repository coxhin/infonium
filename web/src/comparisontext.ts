import { pieceStarts, translatedText, type Area, type AreaText, type Piece } from "./areas";
import { pointOffset, unitOffset, unitOffsets } from "./blocktext";
import type { Block, TranslatedBlock } from "./client";
import { sentencePairs, type SentencePair, type Stretch } from "./sentences";
import { SEGMENT_GAP } from "./translated";
import { offsetAt, piecesOf, rangeIn, textOf } from "./textpieces";

type Language = "source" | "translation";

export type Paragraph = {
  number: number;
  page: number;
  source: Piece;
  translation: Piece;
  areas: Area[];
  starts: Map<string, number>;
};

export type Match = { number: number; sentence?: SentencePair };

// The same translation may cover several columns or pages. Keep its text whole
// for the panel and record each area's start once, including any segment gaps.
const paragraphs = new WeakMap<TranslatedBlock, Paragraph>();
export function paragraphOf(
  number: number,
  block: Block,
  translated: TranslatedBlock,
  areas: AreaText[],
): Paragraph | undefined {
  const first = areas[0];
  if (first === undefined) {
    return undefined;
  }
  const kept = paragraphs.get(translated);
  if (kept !== undefined) {
    return kept;
  }
  const translation = translatedText(translated, SEGMENT_GAP);
  const starts = new Map<string, number>();
  pieceStarts(translation.text, areas).forEach((start, index) => {
    const area = areas[index];
    if (area && start !== undefined) {
      starts.set(area.key, start);
    }
  });
  const paragraph = {
    number,
    page: first.area.page,
    areas: areas.map(({ area }) => area),
    source: { text: block.text, marks: "marks" in block ? block.marks : [] },
    translation,
    starts,
  };
  paragraphs.set(translated, paragraph);
  return paragraph;
}

// Align only visited paragraphs. A retranslation gets its own offsets and pairs.
const aligned = new WeakMap<Paragraph, SentencePair[]>();
export function sentenceAt(
  paragraph: Paragraph,
  language: Language,
  at: number | undefined,
): SentencePair | undefined {
  if (at === undefined) {
    return undefined;
  }
  let pairs = aligned.get(paragraph);
  if (pairs === undefined) {
    pairs = sentencePairs(paragraph.source.text, paragraph.translation.text);
    aligned.set(paragraph, pairs);
  }
  return pairs.find((pair) => pair[language].start <= at && at < pair[language].end);
}

// The browser counts UTF-16 units, the document counts code points. List markers
// live outside the translated text and a rendered formula counts as its LaTeX.
export function characterUnder(element: HTMLElement, x: number, y: number): number | undefined {
  const caret = document.caretPositionFromPoint(x, y);
  if (!caret || !element.contains(caret.offsetNode)) {
    return undefined;
  }
  const pieces = piecesOf(element);
  const offset = offsetAt(pieces, caret.offsetNode, caret.offset, "start");
  const text = pieces.map((piece) => piece.text).join("");
  if (!text) {
    return undefined;
  }
  return Math.min(pointOffset(unitOffsets(text), offset, "start"), [...text].length - 1);
}

export function sentenceRange(
  element: HTMLElement,
  stretch: Stretch,
  start = 0,
): Range[] {
  const offsets = unitOffsets(textOf(element));
  const from = Math.max(0, stretch.start - start);
  const to = Math.min(offsets.length - 1, stretch.end - start);
  return from < to ? [rangeIn(element, unitOffset(offsets, from), unitOffset(offsets, to))] : [];
}

// A separate, temporary highlight leaves the user's selection, saved marks and
// citation glow undisturbed. No spans are inserted in text fitted to the PDF.
export function lightSentences(name: string, ranges: Range[]): () => void {
  const light = new Highlight(...ranges);
  CSS.highlights.set(name, light);
  return () => {
    if (CSS.highlights.get(name) === light) {
      CSS.highlights.delete(name);
    }
  };
}
