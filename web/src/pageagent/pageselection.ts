import type { Block } from "../client";
import type { BlockSpan, Box } from "../pagemessages";
import type { PageHighlights } from "./pagehighlights";
import { heldTextOf, trimmedSpan, type Span } from "./pagewords";
import { TRANSLATION_ELEMENT, type WrittenPage, type Holders } from "./pagewriter";

// A passage the reader selects in the page a web article was read from: from the selection to
// the stretches of the blocks' texts it covers, and how it is handed over to the reader.

// How long a selection made otherwise than by dragging, with the keyboard or by the handles of
// a touch screen, stays as it is before it is taken as made, in milliseconds.
const SETTLING = 400;
// A line of the selection is one whose boxes are no taller than this many times its last
// character's: taller boxes are those of whole elements the selection holds.
const LINE_HEIGHTS = 2;

// Places in the page are found by walking from node to node, never by comparing two places: a
// browser compares them by counting the siblings of the nodes compared, thousands in a long page.

// The node a place in the page stands just before, at any depth; none at the page's end.
function nodeAfter(container: Node, offset: number): Node | null {
  if (container.nodeType === Node.TEXT_NODE) {
    return offset < (container.textContent ?? "").length ? container : following(container);
  }
  return container.childNodes[offset] ?? following(container);
}

// The node a place in the page stands just after, the deepest of the nodes that end there;
// none at the page's start.
function nodeBefore(container: Node, offset: number): Node | null {
  if (container.nodeType === Node.TEXT_NODE) {
    return offset > 0 ? container : preceding(container);
  }
  const before = container.childNodes[offset - 1];
  return before === undefined ? preceding(container) : deepestLast(before);
}

function deepestLast(node: Node): Node {
  let last = node;
  while (last.lastChild !== null) {
    last = last.lastChild;
  }
  return last;
}

// The node after a node and all it holds.
function following(node: Node): Node | null {
  for (let at: Node | null = node; at !== null; at = at.parentNode) {
    if (at.nextSibling !== null) {
      return at.nextSibling;
    }
  }
  return null;
}

// The node before a node, the deepest of those that end there.
function preceding(node: Node): Node | null {
  const sibling = node.previousSibling;
  return sibling === null ? node.parentNode : deepestLast(sibling);
}

function elementOf(node: Node): Element | null {
  return node.nodeType === Node.ELEMENT_NODE ? (node as Element) : node.parentElement;
}

// The elements that stand for blocks or cells that a selection reaches into, in the page's
// order: from the first that holds or follows its start to the last that holds or precedes its
// end, each found by walking the page from that end of the selection to the nearest of them.
function holdersIn(holders: Holders, selection: Range): Element[] {
  const start = nodeAfter(selection.startContainer, selection.startOffset);
  let first = start === null ? null : (elementOf(start)?.closest(holders.selector) ?? null);
  for (
    let node = start;
    first === null && node !== null;
    node = node.firstChild ?? following(node)
  ) {
    first = holders.places.has(node as Element) ? (node as Element) : null;
  }
  let last: Element | null = null;
  for (
    let node = nodeBefore(selection.endContainer, selection.endOffset);
    last === null && node !== null;
    node = preceding(node)
  ) {
    last = elementOf(node)?.closest(holders.selector) ?? null;
  }
  const from = first === null ? undefined : holders.places.get(first)?.order;
  const to = last === null ? undefined : holders.places.get(last)?.order;
  return from === undefined || to === undefined ? [] : holders.ordered.slice(from, to + 1);
}

// A selection's part in an element it reaches into: the element's contents, from the
// selection's start where that lies in it, to the selection's end where that lies in it.
function partIn(selection: Range, element: Element): Range {
  const part = element.ownerDocument.createRange();
  part.selectNodeContents(element);
  if (element.contains(selection.startContainer)) {
    part.setStart(selection.startContainer, selection.startOffset);
  }
  if (element.contains(selection.endContainer)) {
    part.setEnd(selection.endContainer, selection.endOffset);
  }
  return part;
}

function holdsWords(range: Range): boolean {
  return range.toString().trim() !== "";
}

// The stretch of an element's text that a selection covers words of. Where the selection
// holds the element whole, where the element shows the text's translation in its place, or
// where the selection covers words of the translation shown after the text and none of the
// text, it is the whole text.
function selectedIn(
  writtenPage: WrittenPage,
  element: Element,
  text: string,
  selection: Range,
): Span | undefined {
  const whole =
    !element.contains(selection.startContainer) && !element.contains(selection.endContainer);
  if (whole) {
    return (element.textContent ?? "").trim() === "" ? undefined : trimmedSpan(text);
  }
  const part = partIn(selection, element);
  if (!holdsWords(part)) {
    return undefined;
  }
  const shown = writtenPage.shownIn(element);
  if (shown === "translation") {
    return trimmedSpan(text);
  }
  const span = writtenPage.wordsOf(element, text).spanOf(part);
  if (span !== null) {
    return span;
  }
  const translation = shown === "both" ? element.querySelector(TRANSLATION_ELEMENT) : null;
  return translation !== null && holdsWords(partIn(part, translation))
    ? trimmedSpan(text)
    : undefined;
}

// The passage a selection is in the document: for each block whose elements it covers words
// of, the stretch of the block's text those words are, in the order of the document. None
// where it covers no words of any.
export function selectedPassage(
  writtenPage: WrittenPage,
  holders: Holders,
  blocks: Block[],
  selection: Range,
): BlockSpan[] | undefined {
  const spans = new Map<number, Span>();
  for (const element of holdersIn(holders, selection)) {
    const place = holders.places.get(element);
    const block = place === undefined ? undefined : blocks[place.number];
    const held =
      block === undefined || place === undefined ? undefined : heldTextOf(block, place);
    const span =
      held === undefined ? undefined : selectedIn(writtenPage, element, held.text, selection);
    if (place === undefined || held === undefined || span === undefined) {
      continue;
    }
    const known = spans.get(place.number);
    const start = span.start + held.offset;
    const end = span.end + held.offset;
    spans.set(place.number, {
      start: Math.min(start, known?.start ?? start),
      end: Math.max(end, known?.end ?? end),
    });
  }
  const passage = [...spans.entries()]
    .sort(([first], [second]) => first - second)
    .map(([block, { start, end }]) => ({ block, start, end }));
  return passage.length === 0 ? undefined : passage;
}

// The last character of a selection that is not white space, as a range of the page, and the
// part of the selection in the text that holds it, up to it. The page is walked back from the
// selection's end, never further than its start.
function lastCharacter(selection: Range): { character: Range; line: Range } | undefined {
  const page = selection.startContainer.ownerDocument;
  const start = selection.startContainer;
  if (page === null) {
    return undefined;
  }
  for (
    let node = nodeBefore(selection.endContainer, selection.endOffset);
    node !== null;
    node = node.contains(start) ? null : preceding(node)
  ) {
    if (node.nodeType !== Node.TEXT_NODE) {
      continue;
    }
    const text = node.textContent ?? "";
    const from = node === start ? selection.startOffset : 0;
    let end = node === selection.endContainer ? selection.endOffset : text.length;
    while (end > from && (text[end - 1] ?? " ").trim() === "") {
      end -= 1;
    }
    if (end > from) {
      const character = page.createRange();
      character.setStart(node, Math.max(from, end - 1));
      character.setEnd(node, end);
      if (character.getBoundingClientRect().height > 0) {
        const line = page.createRange();
        line.setStart(node, from);
        line.setEnd(node, end);
        return { character, line };
      }
    }
  }
  return undefined;
}

// Where a selection ends, in the page's window: the boxes of its last line, up to and with its
// last character, as far as the text that holds that character reaches.
function endOf(selection: Range): Box | undefined {
  const found = lastCharacter(selection);
  const last = found?.character.getBoundingClientRect();
  if (found === undefined || last === undefined) {
    return undefined;
  }
  const left = [...found.line.getClientRects()]
    .filter(
      (box) =>
        box.height > 0 &&
        box.height <= last.height * LINE_HEIGHTS &&
        box.top < last.bottom &&
        box.bottom > last.top &&
        box.left <= last.left,
    )
    .reduce((leftmost, box) => Math.min(leftmost, box.left), last.left);
  return { x: left, y: last.top, width: last.right - left, height: last.height };
}

function samePlace(one: Box, other: Box): boolean {
  return (
    one.x === other.x &&
    one.y === other.y &&
    one.width === other.width &&
    one.height === other.height
  );
}

// What the page tells the reader of what the reader selects and presses in it.
export type Handing = {
  selected: (spans: BlockSpan[], end: Box) => void;
  unselected: () => void;
  pressed: (highlight: string) => void;
};

// What a selection is read against: the page as infonium has written it, its highlights, its
// elements that stand for blocks, and the blocks; none while the page hands nothing over, as when
// its view is not on show or nothing can be marked.
export type Selectable = {
  writtenPage: WrittenPage;
  highlights: PageHighlights;
  holders: Holders;
  blocks: Block[];
};

// The reader's selections and presses in the page, handed over: a selection once the pointer that
// made it is let go, or once one made otherwise has settled; that it is gone as soon as it is;
// and, while one is handed over, where it ends whenever the page scrolls it elsewhere, with the
// same passage. Where it ends in the reader's window the reader works out, as only it knows where
// the frame stands there.
export class PageSelection {
  private readonly page: Document;
  private readonly selectable: () => Selectable | undefined;
  private readonly handing: Handing;
  private pressing = false;
  private handed: { spans: BlockSpan[]; end: Box } | undefined;
  private settling = 0;
  private moving = 0;

  constructor(
    page: Document,
    view: Window,
    selectable: () => Selectable | undefined,
    handing: Handing,
  ) {
    this.page = page;
    this.selectable = selectable;
    this.handing = handing;
    const passive = { passive: true };
    const scrolling = { capture: true, passive: true };
    page.addEventListener("pointerdown", () => (this.pressing = true), passive);
    page.addEventListener("pointerup", this.released, passive);
    page.addEventListener("pointercancel", this.released, passive);
    page.addEventListener("selectionchange", this.changed);
    page.addEventListener("click", this.clicked);
    view.addEventListener("scroll", this.moved, scrolling);
    view.addEventListener("resize", this.moved, passive);
  }

  // The elements that stand for blocks that the selection reaches into.
  selectedHolders(): Element[] {
    const range = this.rangeOf();
    const holders = this.selectable()?.holders;
    return range === undefined || holders === undefined ? [] : holdersIn(holders, range);
  }

  // Takes the selection off show, and says it is gone.
  clear(): void {
    this.page.getSelection()?.removeAllRanges();
    this.letGo();
  }

  // Says the selection handed over is gone, where one is, and leaves it on show.
  letGo(): void {
    clearTimeout(this.settling);
    if (this.handed !== undefined) {
      this.handed = undefined;
      this.handing.unselected();
    }
  }

  private rangeOf(): Range | undefined {
    const selection = this.page.getSelection();
    return selection !== null && selection.rangeCount > 0 && !selection.isCollapsed
      ? selection.getRangeAt(0)
      : undefined;
  }

  private handOver(): void {
    clearTimeout(this.settling);
    const range = this.rangeOf();
    const selectable = this.selectable();
    const spans =
      range === undefined || selectable === undefined
        ? undefined
        : selectedPassage(selectable.writtenPage, selectable.holders, selectable.blocks, range);
    const end = range === undefined || spans === undefined ? undefined : endOf(range);
    if (spans === undefined || end === undefined) {
      this.letGo();
      return;
    }
    this.handed = { spans, end };
    this.handing.selected(spans, end);
  }

  private readonly released = (): void => {
    this.pressing = false;
    setTimeout(() => this.handOver());
  };

  private readonly changed = (): void => {
    clearTimeout(this.settling);
    if (this.page.getSelection()?.isCollapsed !== false) {
      this.letGo();
    } else if (!this.pressing) {
      this.settling = window.setTimeout(() => this.handOver(), SETTLING);
    }
  };

  // The passage stays as it was; only where it ends is told again, and only when that has
  // changed.
  private readonly moved = (): void => {
    if (this.handed === undefined || this.moving !== 0) {
      return;
    }
    this.moving = requestAnimationFrame(() => {
      this.moving = 0;
      const range = this.rangeOf();
      const end = range === undefined ? undefined : endOf(range);
      const handed = this.handed;
      if (handed === undefined) {
        return;
      }
      if (end === undefined) {
        this.letGo();
      } else if (!samePlace(end, handed.end)) {
        this.handed = { spans: handed.spans, end };
        this.handing.selected(handed.spans, end);
      }
    });
  };

  private readonly clicked = (event: MouseEvent): void => {
    const selectable = this.selectable();
    const highlight = selectable?.highlights.pressed(selectable.holders, event);
    if (highlight !== undefined) {
      this.handing.pressed(highlight);
    }
  };
}
