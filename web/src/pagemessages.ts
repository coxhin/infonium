import type { Block, Mark, PageBlocks } from "./client";
import { READER_INPUT, type ReaderInput } from "./hearing";
import type { Marked } from "./marking";
import type { ZoomPoint } from "./readingzoom";
import type { Setting } from "./setting";

// What the reader and the agent of a kept page say to each other. The page stands in a frame of
// the reader's whose sandbox gives it an origin of its own, so the reader cannot reach into it, nor
// it into the reader: the two talk by messages alone. The agent says hello to the frame's parent
// once, as soon as it runs, and the reader answers with a port; every other message goes over that
// port. Each side looks at the kind and the shape of every message it gets, and lets go of what it
// does not know. The reader trusts nothing the page says: a selection or a press it tells of can do
// no more than the reader's own, and nothing of it goes into the reader's page as markup.

// The origin the hello and the answer are sent to: any, as the page's origin is one of its own,
// which no other origin names, and the agent knows nothing of the reader's. Each goes to one window
// alone, the hello to the frame's parent and the answer to the frame's.
export const ANY_ORIGIN = "*";

// The agent's first word, with the id of the item whose page it stands in, as the page's root
// names it, or none; and the reader's answer, which carries the port.
export const HELLO = "infonium-page-hello";
export const ANSWER = "infonium-page-answer";
export type Hello = { kind: typeof HELLO; item: string | null };
export type Answer = { kind: typeof ANSWER };

// A box, in the coordinates of the page's window.
export type Box = { x: number; y: number; width: number; height: number };
// A stretch of a block's text, from a character's offset to the offset after the last, in code
// points.
export type BlockSpan = { block: number; start: number; end: number };
// The part of the frame, in the frame's own coordinates, that the window shows the reader.
export type Room = { top: number; bottom: number };
// The colours a passage pointed at glows in on a page whose words are dark, and on one whose words
// are light.
export type Glows = { light: string; dark: string };
// The attributes by which the page's elements say which block or cell they stand for, and the
// blocks that have an element of their own.
export type Placing = Pick<PageBlocks, "block_attribute" | "cell_attribute" | "placed">;

// A block's translation as it is written into the page: the pieces of its text, each in the marks
// that hold it, the first innermost; or a table's, as rows of cells, each with whether it says what
// the source's cell says, as a number does.
export type WrittenPiece = { text: string; marks: Mark[] };
export type WrittenCell = { text: string; likeSource: boolean };
export type WrittenBlock =
  | { kind: "text"; pieces: WrittenPiece[] }
  | { kind: "table"; cells: WrittenCell[][] };

// What the reader asks the page to show, part by part; a part that changes is sent again whole.
export type PageState = {
  // The app the page is shown in: its origin, to which no link of the page leads, and the colours
  // of its glow.
  app: { origin: string; glows: Glows };
  // The document whose page this is, and where its blocks stand in the page.
  document: { id: string; blocks: Block[] } & Placing;
  // What the page's blocks show: their source, their translation, or both, the translation by
  // block number, in the language of the tag.
  writing: { setting: Setting; translation: [number, WrittenBlock][]; lang: string | null };
  // The reader's highlights, the one open in the notebook, and whether the page hands over the
  // reader's selections and presses.
  highlights: { marked: Marked[]; opened: string | null; handed: boolean };
  // The passage pointed at, each act of pointing by a number of its own, or none.
  pointed: { act: number; spans: BlockSpan[] } | null;
  // Whether the view is on show, and the room the window shows of the frame.
  view: { onShow: boolean; room: Room };
};
export type StatePart = keyof PageState;
// Every part of the state, in the order the page takes them up.
export const STATE_PARTS: readonly StatePart[] = [
  "app",
  "document",
  "writing",
  "highlights",
  "pointed",
  "view",
];

// What the reader tells the page: a change of what it shows, each change by a number of its own;
// a pinch over the frame that the browser delivered to the reader;
// to take where the reader stands, to put them back there, and that the keeping is over; to let go
// of the selection; to report the mouse back on the page; and that the reader has moved
// in the app, which ends the following of a passage.
export const TO_PAGE = {
  state: "state",
  zoom: "zoom",
  stand: "stand",
  putBack: "put-back",
  stood: "stood",
  unselect: "unselect",
  watchPointer: "watch-pointer",
  moved: "moved",
} as const;
export type StateChange = { kind: typeof TO_PAGE.state; number: number } & Partial<PageState>;
export type ToPage =
  | StateChange
  | { kind: typeof TO_PAGE.zoom; factor: number; point: ZoomPoint; continuing: boolean }
  | { kind: typeof TO_PAGE.stand }
  | { kind: typeof TO_PAGE.putBack }
  | { kind: typeof TO_PAGE.stood }
  | { kind: typeof TO_PAGE.unselect }
  | { kind: typeof TO_PAGE.watchPointer }
  | { kind: typeof TO_PAGE.moved };

// What the page tells the reader: that it shows what a change asked for; that the passage of an
// act of pointing has no place in it; a selection handed over, with where it ends, or that it is
// gone; a press on a highlight; the mouse back on the page or a request to dismiss a preview;
// the reader's input in it; whether it holds where the reader stands; that it no longer follows
// a passage; and that it is being left for another document.
export const TO_READER = {
  shown: "shown",
  lost: "lost",
  selected: "selected",
  unselected: "unselected",
  pressed: "pressed",
  entered: "entered",
  dismissPreview: "dismiss-preview",
  input: "input",
  standing: "standing",
  unfollowed: "unfollowed",
  left: "left",
} as const;
export type ToReader =
  | { kind: typeof TO_READER.shown; state: number }
  | { kind: typeof TO_READER.lost; act: number }
  | { kind: typeof TO_READER.selected; spans: BlockSpan[]; end: Box }
  | { kind: typeof TO_READER.unselected }
  | { kind: typeof TO_READER.pressed; highlight: string }
  | { kind: typeof TO_READER.entered }
  | { kind: typeof TO_READER.dismissPreview }
  | { kind: typeof TO_READER.input; input: ReaderInput }
  | { kind: typeof TO_READER.standing; held: boolean }
  | { kind: typeof TO_READER.unfollowed }
  | { kind: typeof TO_READER.left };

type Fields = Record<string, unknown>;

function isFields(value: unknown): value is Fields {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isCount(value: unknown): value is number {
  return Number.isSafeInteger(value) && (value as number) >= 0;
}

function isMeasure(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isBox(value: unknown): value is Box {
  return (
    isFields(value) &&
    isMeasure(value.x) &&
    isMeasure(value.y) &&
    isMeasure(value.width) &&
    isMeasure(value.height)
  );
}

function isSpan(value: unknown): value is BlockSpan {
  return (
    isFields(value) &&
    isCount(value.block) &&
    isCount(value.start) &&
    isCount(value.end) &&
    value.start < value.end
  );
}

function isInput(value: unknown): value is ReaderInput {
  return READER_INPUT.some((input) => input === value);
}

// The hello of a page's agent, where a message is one.
export function helloOf(data: unknown): Hello | undefined {
  return isFields(data) &&
    data.kind === HELLO &&
    (typeof data.item === "string" || data.item === null)
    ? { kind: HELLO, item: data.item }
    : undefined;
}

// Whether a message is the reader's answer to the hello.
export function isAnswer(data: unknown): data is Answer {
  return isFields(data) && data.kind === ANSWER;
}

// What the page told, where it is something the reader knows, of the shape it has, written anew
// from what it holds alone.
export function toldByPage(data: unknown): ToReader | undefined {
  if (!isFields(data)) {
    return undefined;
  }
  switch (data.kind) {
    case TO_READER.unselected:
    case TO_READER.entered:
    case TO_READER.dismissPreview:
    case TO_READER.unfollowed:
    case TO_READER.left:
      return { kind: data.kind };
    case TO_READER.shown:
      return isCount(data.state) ? { kind: data.kind, state: data.state } : undefined;
    case TO_READER.lost:
      return isCount(data.act) ? { kind: data.kind, act: data.act } : undefined;
    case TO_READER.selected: {
      const { spans, end } = data;
      return Array.isArray(spans) && spans.length > 0 && spans.every(isSpan) && isBox(end)
        ? {
            kind: data.kind,
            spans: spans.map(({ block, start, end: after }) => ({ block, start, end: after })),
            end: { x: end.x, y: end.y, width: end.width, height: end.height },
          }
        : undefined;
    }
    case TO_READER.pressed:
      return typeof data.highlight === "string"
        ? { kind: data.kind, highlight: data.highlight }
        : undefined;
    case TO_READER.input:
      return isInput(data.input) ? { kind: data.kind, input: data.input } : undefined;
    case TO_READER.standing:
      return typeof data.held === "boolean" ? { kind: data.kind, held: data.held } : undefined;
    default:
      return undefined;
  }
}

// The shape of each part of the state, as far as the page looks: only the reader, which holds the
// port, tells the page anything.
const PART_SHAPES: Record<StatePart, (part: unknown) => boolean> = {
  app: (part) => isFields(part) && typeof part.origin === "string" && isFields(part.glows),
  document: (part) => isFields(part) && Array.isArray(part.blocks) && Array.isArray(part.placed),
  writing: (part) => isFields(part) && Array.isArray(part.translation),
  highlights: (part) => isFields(part) && Array.isArray(part.marked),
  pointed: (part) => part === null || (isFields(part) && Array.isArray(part.spans)),
  view: (part) => isFields(part) && typeof part.onShow === "boolean" && isFields(part.room),
};

// What the reader told, where it is something the page knows, of the shape it has.
export function toldByReader(data: unknown): ToPage | undefined {
  if (!isFields(data)) {
    return undefined;
  }
  switch (data.kind) {
    case TO_PAGE.state: {
      const shaped = Object.entries(PART_SHAPES).every(
        ([part, shape]) => !(part in data) || shape(data[part]),
      );
      return shaped && isCount(data.number) ? (data as StateChange) : undefined;
    }
    case TO_PAGE.zoom: {
      const { factor, point, continuing } = data;
      return isMeasure(factor) &&
        factor > 0 &&
        isFields(point) &&
        isMeasure(point.clientX) &&
        isMeasure(point.clientY) &&
        typeof continuing === "boolean"
        ? {
            kind: data.kind,
            factor,
            point: { clientX: point.clientX, clientY: point.clientY },
            continuing,
          }
        : undefined;
    }
    case TO_PAGE.stand:
    case TO_PAGE.putBack:
    case TO_PAGE.stood:
    case TO_PAGE.unselect:
    case TO_PAGE.watchPointer:
    case TO_PAGE.moved:
      return { kind: data.kind };
    default:
      return undefined;
  }
}
