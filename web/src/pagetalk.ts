import { cellTexts, cutAtMarks } from "./blocktext";
import type { Anchors, Block, TranslatedBlock } from "./client";
import { bringReaderToTop, roomInFrame } from "./frameroom";
import { heardInFrame, inFrames, READER_INPUT, WATCH_FRAME_POINTER } from "./hearing";
import type { Marking, Selected } from "./marking";
import {
  ANSWER,
  ANY_ORIGIN,
  helloOf,
  STATE_PARTS,
  TO_PAGE,
  TO_READER,
  toldByPage,
  type Answer,
  type BlockSpan,
  type Hello,
  type Box,
  type Glows,
  type PageState,
  type StateChange,
  type StatePart,
  type ToPage,
  type WrittenBlock,
} from "./pagemessages";
import { listenForZoom } from "./readingzoom";
import type { Standing } from "./standing";
import { SEGMENT_GAP } from "./translated";

// The reader's side of the talk with the agent of a kept page (pagemessages.ts): the hello taken
// from the frame alone, once for each address the frame is given and once more each time its page
// says it goes, as when the frame is loaded again, and answered with a port; what the page is to
// show, told part by part as it changes; and what the page tells, taken as far as it is something
// the reader asked for.

// How long a change that changes the reader's width waits for the page to say where the reader
// stands in it, in milliseconds; past it, the change is made without keeping the reader's place.
const ANSWERED_WITHIN = 200;
// How long after the frame's page has loaded its agent may still say hello, in milliseconds;
// past it, the frame holds something else.
const HELLO_GRACE = 1000;
// How long a hello heard while the page before it is still talked with waits for that page to
// say it goes, in milliseconds: Safari's engine delivers a reloaded page's hello first, and the
// word of the page it replaces at once after. Past it, the hello has replaced the page.
const LEFT_WITHIN = 200;
// The parts of the state the view gives whole; the room the window gives the frame is measured.
const GIVEN_PARTS = STATE_PARTS.filter(
  (part): part is Exclude<StatePart, "view"> => part !== "view",
);

// The colours a kept page's glow takes, which tokens.css names among the reader's. One the
// reader's root does not give, as when its variable was renamed, would leave every rule of the
// page's glow without a colour, and the page would never glow and never say why: it fails at once.
const GLOW_VARIABLES: Record<keyof Glows, string> = {
  light: "--glow-light",
  dark: "--glow-dark",
};

export function readerGlows(): Glows {
  const root = getComputedStyle(document.documentElement);
  const colour = (variable: string) => {
    const given = root.getPropertyValue(variable).trim();
    if (!CSS.supports("color", given)) {
      throw new Error(`The reader's root gives a kept page no colour to glow in: ${variable}.`);
    }
    return given;
  };
  return { light: colour(GLOW_VARIABLES.light), dark: colour(GLOW_VARIABLES.dark) };
}

// A block's translation as the page writes it: a text's segments as pieces between the ends of
// its marks, one after another as sentences of one paragraph are; a table's text as rows of
// cells, each with whether it says what the source's cell says.
export function writtenBlock(block: Block, translated: TranslatedBlock): WrittenBlock {
  if (block.kind === "table") {
    const sources = cellTexts(block, block.text);
    const text = translated.segments.map((segment) => segment.text).join(SEGMENT_GAP);
    return {
      kind: "table",
      cells: cellTexts(block, text).map((row, rowNumber) =>
        row.map((cell, cellNumber) => ({
          text: cell,
          likeSource: cell.trim() === sources[rowNumber]?.[cellNumber]?.trim(),
        })),
      ),
    };
  }
  return {
    kind: "text",
    pieces: translated.segments.flatMap((segment, index) => [
      ...(index > 0 ? [{ text: SEGMENT_GAP, marks: [] }] : []),
      ...cutAtMarks(segment.text, segment.marks),
    ]),
  };
}

export function writtenTranslation(
  blocks: Block[],
  translated: ReadonlyMap<number, TranslatedBlock>,
): [number, WrittenBlock][] {
  return [...translated].flatMap(([number, translation]) => {
    const block = blocks[number];
    return block === undefined ? [] : [[number, writtenBlock(block, translation)]];
  });
}

// What the view is told of the talk: that the page has shown what it was asked for the first
// time, why it cannot be shown, and that the passage pointed at has no place in it.
export type Heard = {
  onRevealed: () => void;
  onFailed: (reason: "other" | "replaced") => void;
  onLost: () => void;
};

// What the view is when the page is told something: the item, its blocks, and whether, and how,
// a selection is handed over.
type Latest = { itemId: string; blocks: Block[]; marking: Marking; handing: boolean };

type Handed = { spans: BlockSpan[]; end: Box; selected: Selected };

function sameSpans(one: BlockSpan[], other: BlockSpan[]): boolean {
  return (
    one.length === other.length &&
    one.every(
      (span, index) =>
        span.block === other[index]?.block &&
        span.start === other[index]?.start &&
        span.end === other[index]?.end,
    )
  );
}

function sameBox(one: DOMRect, other: DOMRect): boolean {
  return (
    one.x === other.x &&
    one.y === other.y &&
    one.width === other.width &&
    one.height === other.height
  );
}

function clamp(value: number, least: number, most: number): number {
  return Math.min(Math.max(value, least), Math.max(least, most));
}

export class PageTalk {
  private readonly heardBy: Heard;
  private latest: Latest;
  private frame: HTMLIFrameElement | null = null;
  // Whether a hello is awaited from the frame, as its page was last asked for, and the port the
  // talk goes on over once one has come.
  private awaited = false;
  private port: MessagePort | undefined;
  // A hello heard from the frame before the page talked with has said it goes, and the wait for
  // that page's word.
  private early: Hello | undefined;
  private earlyWait = 0;
  // What the page is to show, and what of it it was last told, by part.
  private wanted: { parts: Omit<PageState, "view">; onShow: boolean } | undefined;
  private told: Partial<PageState> = {};
  private changes = 0;
  // The change that last brought the view on show, which the frame is hidden until the page has
  // shown, and whether the page has shown anything yet.
  private showing = 0;
  private revealed = false;
  // The act of pointing last brought into view while on show, the one whose loss was told, and
  // whether the page follows that act's passage.
  private brought: number | undefined;
  private lostTold: number | undefined;
  private following = false;
  private handed: Handed | undefined;
  private watching = 0;
  private frameAt: DOMRect | undefined;
  private standingAnswered: ((held: boolean) => void) | undefined;
  private unanswered = 0;
  private ending = new AbortController();
  private readonly frameSized = new ResizeObserver(() => this.resized());

  constructor(latest: Latest, heardBy: Heard) {
    this.latest = latest;
    this.heardBy = heardBy;
  }

  // Hears the window, as the view comes; ends the talk, as the view is taken away.
  begin(): void {
    this.ending = new AbortController();
    const { signal } = this.ending;
    addEventListener("message", this.hello, { signal });
    const heard = { capture: true, passive: true, signal };
    addEventListener("scroll", this.frameShifted, heard);
    addEventListener("resize", this.resized, { passive: true, signal });
    for (const kind of READER_INPUT) {
      addEventListener(kind, this.inApp, heard);
    }
    inFrames.addEventListener(
      WATCH_FRAME_POINTER,
      () => {
        if (this.wanted?.onShow) {
          this.post({ kind: TO_PAGE.watchPointer });
        }
      },
      { signal },
    );
    if (this.frame !== null) {
      this.frameSized.observe(this.frame);
    }
  }

  end(): void {
    this.drop();
    this.ending.abort();
    this.frameSized.disconnect();
    cancelAnimationFrame(this.watching);
    this.watching = 0;
  }

  // Takes what the view is now, for what the page tells next.
  update(latest: Latest): void {
    this.latest = latest;
    if (!latest.handing) {
      this.letGo();
    }
  }

  // Whether the page has said hello, as it stands in the frame now.
  arrived(): boolean {
    return this.port !== undefined;
  }

  // The frame's page is asked for: the page that answers says hello, and nothing said before it
  // is heard any longer. The frame is hidden until the page has shown what it is asked.
  expect(frame: HTMLIFrameElement): void {
    this.drop();
    if (this.frame !== frame) {
      this.frameSized.disconnect();
      this.frameSized.observe(frame);
    }
    this.frame = frame;
    this.revealed = false;
    this.awaiting(frame);
  }

  private awaiting(frame: HTMLIFrameElement): void {
    this.awaited = true;
    frame.style.visibility = "hidden";
  }

  // The frame's page has loaded: where it has not said hello, and does not soon, the frame holds
  // something else, as the refusal of an address whose pass has ended.
  loaded(onUnanswered: () => void): void {
    clearTimeout(this.unanswered);
    if (this.awaited) {
      this.unanswered = window.setTimeout(() => this.awaited && onUnanswered(), HELLO_GRACE);
    }
  }

  // Tells the page what to show, as far as that has changed since it was last told: each part
  // the view gives anew, and the room the window shows of the frame. A new act of pointing, or
  // one on show again, at a passage whose blocks have elements in the page, first brings the
  // reader to the top of the window where that scrolls, as the passage is brought into the room.
  show(parts: Omit<PageState, "view">, onShow: boolean): void {
    this.wanted = { parts, onShow };
    const frame = this.frame;
    if (this.port === undefined || frame === null) {
      return;
    }
    const pointed = parts.pointed;
    if (!onShow || pointed === null) {
      this.brought = undefined;
      this.lostTold = undefined;
      this.following = false;
    } else if (pointed.act !== this.brought) {
      this.brought = pointed.act;
      this.following = pointed.spans.some((span) => parts.document.placed.includes(span.block));
      if (this.following) {
        bringReaderToTop(frame);
      }
    }
    const change: Partial<PageState> = {};
    for (const part of GIVEN_PARTS) {
      if (this.told[part] !== parts[part]) {
        Object.assign(change, { [part]: parts[part] });
      }
    }
    const view = { onShow, room: roomInFrame(frame) };
    const before = this.told.view;
    if (
      before === undefined ||
      before.onShow !== view.onShow ||
      before.room.top !== view.room.top ||
      before.room.bottom !== view.room.bottom
    ) {
      change.view = view;
    }
    if (Object.keys(change).length === 0) {
      return;
    }
    Object.assign(this.told, change);
    this.changes += 1;
    if (onShow && before?.onShow !== true) {
      this.showing = this.changes;
      frame.style.visibility = "hidden";
    }
    const message: StateChange = { kind: TO_PAGE.state, number: this.changes, ...change };
    this.post(message);
  }

  // Asks the page where the reader stands in it, while the reader's width is about to change. The
  // page keeps the place itself, as its frame changes its size, until the keeping is over.
  stand(): Promise<Standing | undefined> | undefined {
    if (this.port === undefined) {
      return undefined;
    }
    this.standingAnswered?.(false);
    this.post({ kind: TO_PAGE.stand });
    return new Promise((resolve) => {
      const late = setTimeout(() => answered(false), ANSWERED_WITHIN);
      const answered = (held: boolean) => {
        clearTimeout(late);
        this.standingAnswered = undefined;
        resolve(
          held
            ? {
                putBack: () => this.post({ kind: TO_PAGE.putBack }),
                // The page alone knows whether the reader still stands there, and keeps them
                // there when it does.
                holds: () => false,
                over: () => this.post({ kind: TO_PAGE.stood }),
              }
            : undefined,
        );
      };
      this.standingAnswered = answered;
    });
  }

  // Some browsers deliver a touchpad pinch over a sealed frame to the outer window.
  listenForFrameZoom(): () => void {
    return listenForZoom(
      window,
      (factor, point, continuing) => {
        const frame = this.frame;
        if (frame !== null) {
          const box = frame.getBoundingClientRect();
          this.post({
            kind: TO_PAGE.zoom,
            factor,
            point: {
              clientX: point.clientX - box.left - frame.clientLeft,
              clientY: point.clientY - box.top - frame.clientTop,
            },
            continuing,
          });
        }
      },
      "trackpad",
      (point) =>
        this.port !== undefined &&
        this.frame !== null &&
        document.elementFromPoint(point.clientX, point.clientY) === this.frame,
    );
  }

  private post(message: ToPage): void {
    this.port?.postMessage(message);
  }

  // Forgets the page the frame held, and all it said.
  private drop(): void {
    clearTimeout(this.unanswered);
    clearTimeout(this.earlyWait);
    this.early = undefined;
    this.port?.close();
    this.port = undefined;
    this.awaited = false;
    this.told = {};
    this.brought = undefined;
    this.lostTold = undefined;
    this.following = false;
    this.standingAnswered?.(false);
    this.letGo();
  }

  // The hello is heard from the frame's window alone, once for each time its page is asked for or
  // has said it goes: a page that says hello after it, as another document in the frame, has
  // replaced the page.
  private readonly hello = (event: MessageEvent): void => {
    const view = this.frame?.contentWindow ?? null;
    const hello = helloOf(event.data);
    if (view === null || event.source !== view || hello === undefined) {
      return;
    }
    if (this.awaited) {
      this.answer(hello, view);
    } else if (this.port !== undefined && this.early === undefined) {
      this.early = hello;
      this.earlyWait = window.setTimeout(() => {
        this.drop();
        this.heardBy.onFailed("replaced");
      }, LEFT_WITHIN);
    }
  };

  private answer(hello: Hello, view: Window): void {
    this.awaited = false;
    clearTimeout(this.unanswered);
    if (hello.item !== this.latest.itemId) {
      this.heardBy.onFailed("other");
      return;
    }
    const channel = new MessageChannel();
    channel.port1.onmessage = ({ data }) => this.heard(data);
    const answer: Answer = { kind: ANSWER };
    view.postMessage(answer, { targetOrigin: ANY_ORIGIN, transfer: [channel.port2] });
    this.port = channel.port1;
    if (this.wanted !== undefined) {
      this.show(this.wanted.parts, this.wanted.onShow);
    }
  }

  private heard(data: unknown): void {
    const told = toldByPage(data);
    switch (told?.kind) {
      case TO_READER.shown:
        if (told.state >= this.showing && told.state <= this.changes && this.frame !== null) {
          this.frame.style.visibility = "";
          if (!this.revealed) {
            this.revealed = true;
            this.heardBy.onRevealed();
          }
        }
        break;
      case TO_READER.lost: {
        const act = this.wanted?.onShow === true ? this.wanted.parts.pointed?.act : undefined;
        if (told.act === act && this.lostTold !== act) {
          this.lostTold = act;
          this.following = false;
          this.heardBy.onLost();
        }
        break;
      }
      case TO_READER.selected:
        this.selected(told.spans, told.end);
        break;
      case TO_READER.unselected:
        this.letGo();
        break;
      case TO_READER.pressed: {
        const { marking, handing } = this.latest;
        if (handing && marking.marked.some((highlight) => highlight.id === told.highlight)) {
          marking.onPress(told.highlight);
        }
        break;
      }
      case TO_READER.entered:
        if (this.wanted?.onShow) {
          heardInFrame("pointerenter");
        }
        break;
      case TO_READER.dismissPreview:
        if (this.wanted?.onShow && this.frame !== null && this.frame === document.activeElement) {
          heardInFrame("dismisspreview");
        }
        break;
      case TO_READER.input:
        heardInFrame(told.input);
        break;
      case TO_READER.standing:
        this.standingAnswered?.(told.held);
        break;
      case TO_READER.unfollowed:
        this.following = false;
        break;
      case TO_READER.left: {
        // The page goes, as when the frame is loaded again: the page that comes in its place may
        // say hello once more, and is held to it as the first was; its hello may have come first.
        const early = this.early;
        const view = this.frame?.contentWindow ?? null;
        this.drop();
        if (this.frame !== null) {
          this.awaiting(this.frame);
        }
        if (early !== undefined && view !== null) {
          this.answer(early, view);
        }
        break;
      }
      case undefined:
        break;
    }
  }

  // The passage a selection told by the page is, as anchors of the document's blocks; none where
  // its stretches do not run through the blocks in their order, or one lies outside its block's
  // text. A selection has one stretch in each block it runs through, so no more than there are
  // blocks: one told with more is let go before any block's text is read.
  private anchorsOf(spans: BlockSpan[]): Anchors | undefined {
    const { blocks } = this.latest;
    const documentId = this.wanted?.parts.document.id;
    const ordered = spans.every(
      ({ block }, index) => index === 0 || block > (spans[index - 1]?.block ?? Infinity),
    );
    if (documentId === undefined || spans.length > blocks.length || !ordered) {
      return undefined;
    }
    const anchors = spans.map(({ block, start, end }) => {
      const text = blocks[block]?.text;
      const characters = text === undefined ? [] : [...text];
      return text === undefined || end > characters.length
        ? undefined
        : {
            document_id: documentId,
            block_number: block,
            start,
            end,
            quote: characters.slice(start, end).join(""),
          };
    });
    const [first, ...rest] = anchors;
    return first === undefined || rest.some((anchor) => anchor === undefined)
      ? undefined
      : [first, ...rest.flatMap((anchor) => (anchor === undefined ? [] : [anchor]))];
  }

  // Where a selection that ends at a box of the page's window ends in the reader's window, kept
  // within the frame.
  private atOf(end: Box): DOMRect | undefined {
    const frame = this.frame;
    if (frame === null) {
      return undefined;
    }
    const place = frame.getBoundingClientRect();
    const left = place.left + frame.clientLeft;
    const top = place.top + frame.clientTop;
    const right = left + frame.clientWidth;
    const bottom = top + frame.clientHeight;
    const x = clamp(left + end.x, left, right);
    const y = clamp(top + end.y, top, bottom);
    return new DOMRect(x, y, clamp(end.width, 0, right - x), clamp(end.height, 0, bottom - y));
  }

  private selected(spans: BlockSpan[], end: Box): void {
    const { marking, handing } = this.latest;
    const anchors = handing ? this.anchorsOf(spans) : undefined;
    const at = this.atOf(end);
    if (anchors === undefined || at === undefined) {
      this.letGo();
      return;
    }
    const before = this.handed;
    const same = before !== undefined && sameSpans(before.spans, spans);
    const selected: Selected = {
      anchors: same ? before.selected.anchors : anchors,
      at,
      clear: () => this.post({ kind: TO_PAGE.unselect }),
    };
    this.handed = { spans, end, selected };
    marking.onSelect(selected);
    this.watchFrame();
  }

  private letGo(): void {
    if (this.handed !== undefined) {
      this.handed = undefined;
      this.latest.marking.onSelect(undefined);
    }
  }

  // Where a selection handed over ends is told again where the frame has moved in the window.
  private readonly frameShifted = (): void => {
    const handed = this.handed;
    const at = handed === undefined ? undefined : this.atOf(handed.end);
    if (handed !== undefined && at !== undefined && !sameBox(at, handed.selected.at)) {
      const selected = { ...handed.selected, at };
      this.handed = { ...handed, selected };
      this.latest.marking.onSelect(selected);
    }
  };

  // The app's own layout can move the frame without anything scrolling, as when a line appears
  // above it; while a selection is handed over, the frame's place is looked at each time the
  // browser draws.
  private watchFrame(): void {
    if (this.watching !== 0) {
      return;
    }
    this.frameAt = this.frame?.getBoundingClientRect();
    const look = () => {
      const now = this.frame?.getBoundingClientRect();
      if (this.handed === undefined || now === undefined) {
        this.watching = 0;
        return;
      }
      if (this.frameAt === undefined || !sameBox(now, this.frameAt)) {
        this.frameAt = now;
        this.frameShifted();
      }
      this.watching = requestAnimationFrame(look);
    };
    this.watching = requestAnimationFrame(look);
  }

  // While the page follows a passage, a window or a frame of another size brings the reader to
  // the top again, and tells the page the room it now has.
  private readonly resized = (): void => {
    this.frameShifted();
    const frame = this.frame;
    if (this.following && frame !== null && this.wanted !== undefined) {
      bringReaderToTop(frame);
      this.show(this.wanted.parts, this.wanted.onShow);
    }
  };

  // The reader's input in the app ends the following of a passage in the page.
  private readonly inApp = (): void => {
    if (this.following) {
      this.following = false;
      this.post({ kind: TO_PAGE.moved });
    }
  };
}
