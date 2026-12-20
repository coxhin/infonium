import { dismissesPreview, READER_INPUT, type ReaderInput } from "../hearing";
import {
  ANY_ORIGIN,
  HELLO,
  isAnswer,
  STATE_PARTS,
  TO_PAGE,
  TO_READER,
  toldByReader,
  type BlockSpan,
  type Hello,
  type PageState,
  type Room,
  type StateChange,
  type StatePart,
  type ToReader,
} from "../pagemessages";
import { applyingZoom, listenForZoom, NATURAL_ZOOM, type ZoomBy } from "../readingzoom";
import { standingInText, standsHeld, type Standing } from "../standing";
import { PageHighlights } from "./pagehighlights";
import { PageSelection, type Selectable } from "./pageselection";
import { bringIntoView, keepingPlace, PassageFollowing, placeToKeep } from "./pageroom";
import {
  DARK_SCHEME,
  WrittenPage,
  guardLinks,
  holderOf,
  holdersOf,
  selectorOf,
  writeBlocks,
  writtenOf,
  type Holders,
  type PointedPlace,
  type Written,
} from "./pagewriter";

// infonium's one script in a kept page, which the service writes into the page's head and lets
// run by its hash: whatever the reader does in the page goes through it, as the page's origin is
// not the reader's and the reader cannot reach into it. It guards the page's links and forms from
// the moment it runs, says hello to the frame's parent, takes the port the reader answers with,
// and from then on shows what the reader asks for (pagemessages.ts) and tells the reader what
// happens in the page. It holds nothing of the reader's but what both need, and asks the page
// for nothing: no storage, no cookie, no request.

// The attribute by which the page's root names its item (blockholders.PAGE_ATTRIBUTE).
const PAGE_ATTRIBUTE = "data-infonium-page";
// The state of a document whose HTML is still being parsed, and of one whose stylesheets,
// pictures and frames have all arrived.
const PARSING = "loading";
const LOADED = "complete";
// The input that comes in streams, as the turns of a wheel and the moves of a finger, is told the
// reader at most once in this many milliseconds: the first of a stream is what tells it.
const STREAMED: ReadonlySet<ReaderInput> = new Set(["wheel", "touchmove"]);
const STREAM_TOLD_EVERY = 100;

const view = window;
const page = document;

let port: MessagePort | undefined;
let parsed = page.readyState !== PARSING;
// What the reader has asked the page to show, the parts it has changed since the page last showed
// it, and the number of the last change.
const state: Partial<PageState> = {};
let unsettled = new Set<StatePart>();
let unsettledNumber: number | undefined;
// The translation as it is written, by block number.
let written = new Map<number, Written>();

// The page as infonium shows it, made once the page is parsed and the reader has said how.
type Shown = {
  writtenPage: WrittenPage;
  highlights: PageHighlights;
  selection: PageSelection;
  following: PassageFollowing;
};
let shown: Shown | undefined;
let holders: Holders | undefined;
// Whether the view was on show when the page last showed what was asked, and the act of pointing
// last brought into view while it was.
let wasOnShow = false;
let shownAct: number | undefined;
// Where the reader stood when the reader last asked, and what ends the keeping of that place.
let kept: Standing | undefined;
let keeping: AbortController | undefined;
let zoomFromInput: ZoomBy | undefined;

function tell(message: ToReader): void {
  port?.postMessage(message);
}

function isWhole(given: Partial<PageState>): given is PageState {
  return STATE_PARTS.every((part) => part in given);
}

// The room the reader's window shows of the frame, or the whole frame before the reader has said.
function roomNow(): Room {
  return state.view?.room ?? { top: 0, bottom: view.innerHeight };
}

function selectable(): Selectable | undefined {
  return shown !== undefined &&
    holders !== undefined &&
    state.document !== undefined &&
    state.view?.onShow === true &&
    state.highlights?.handed === true
    ? {
        writtenPage: shown.writtenPage,
        highlights: shown.highlights,
        holders,
        blocks: state.document.blocks,
      }
    : undefined;
}

// Where a stretch of the passage pointed at stands in the page: the element that stands for its
// block, whole, or the stretch's words where the element holds the block's text and they are
// found in it; none where its block has no element.
function pointedPlaceOf(
  writtenPage: WrittenPage,
  asked: PageState,
  span: BlockSpan,
): PointedPlace | undefined {
  const { blocks } = asked.document;
  const block = blocks[span.block];
  const holder = holderOf(page, asked.document, blocks, span.block);
  if (block === undefined || holder === null) {
    return undefined;
  }
  const words =
    block.kind !== "table" && writtenPage.holdsSource(holder)
      ? writtenPage.wordsOf(holder, block.text).wordsOf({ start: span.start, end: span.end })
      : null;
  const whole = page.createRange();
  whole.selectNodeContents(holder);
  return { holder, selector: selectorOf(asked.document, holder), passage: words ?? whole };
}

// Writes into the blocks what the reader asks them to show, keeping the reader's place. A
// selection in an element that is written anew no longer holds the words it was made of, so it
// is taken off show.
function write(now: Shown, asked: PageState): void {
  const { writtenPage, selection } = now;
  const { document: placed, writing, pointed } = asked;
  const first = pointed?.spans[0];
  const holder =
    first === undefined ? null : holderOf(page, placed, placed.blocks, first.block);
  const selected = new Set(selection.selectedHolders());
  keepingPlace(placeToKeep(page, holders?.selector ?? "", holder), view, () => {
    const changed = writeBlocks(
      writtenPage,
      placed,
      placed.blocks,
      writing.setting,
      written,
      writing.lang ?? undefined,
    );
    if (changed.some((element) => selected.has(element))) {
      selection.clear();
    }
  });
}

// Marks the passage pointed at where its blocks have elements, and, at a new act of pointing or
// on coming on show again, brings it into view and follows it; where none has, says it is lost.
function point(now: Shown, asked: PageState): void {
  const { writtenPage, following } = now;
  const pointed = asked.pointed;
  if (pointed === null) {
    writtenPage.unmark();
    following.follow(undefined);
    shownAct = undefined;
    return;
  }
  const first = shownAct !== pointed.act;
  const places = pointed.spans.flatMap((span) => {
    const place = pointedPlaceOf(writtenPage, asked, span);
    return place === undefined ? [] : [place];
  });
  const start = places[0];
  if (start === undefined) {
    writtenPage.unmark();
    following.follow(undefined);
    if (first) {
      tell({ kind: TO_READER.lost, act: pointed.act });
    }
  } else {
    writtenPage.mark(places, first);
    if (first) {
      bringIntoView(view, start.passage, asked.view.room);
      following.follow(start.passage);
    } else {
      following.renew(start.passage);
    }
  }
  shownAct = pointed.act;
}

function draw(now: Shown, asked: PageState): void {
  if (holders !== undefined) {
    const { marked, opened } = asked.highlights;
    now.highlights.draw(holders, asked.document.blocks, marked, opened ?? undefined);
  }
}

// Something changed what the reader may see of the page's words after it was parsed: its
// stylesheets and pictures all arriving, a details element opened or closed, the frame made
// narrower or wider, as the page's own media rules may tell; so its words are found and drawn
// again.
function relaidOut(now: Shown): () => void {
  let relaying = 0;
  const relaid = () => {
    if (relaying === 0) {
      relaying = requestAnimationFrame(() => {
        relaying = 0;
        now.writtenPage.forgetWords();
        if (isWhole(state) && state.view.onShow) {
          point(now, state);
          draw(now, state);
        }
      });
    }
  };
  if (page.readyState !== LOADED) {
    view.addEventListener("load", relaid, { once: true });
  }
  page.addEventListener("toggle", relaid, true);
  view.addEventListener("resize", relaid);
  return relaid;
}

// Keep the frame and its scroll coordinates in the reader's pixels. The body reflows at its
// new size and the article stays near the gesture's midpoint.
function zoomPage(now: Shown, relaid: () => void): void {
  const body = page.body;
  if (body === null) {
    return;
  }
  page.documentElement.style.setProperty("touch-action", "pan-x pan-y", "important");
  const originalZoom = body.style.getPropertyValue("zoom");
  const originalPriority = body.style.getPropertyPriority("zoom");
  let natural = NATURAL_ZOOM;
  let zoom = NATURAL_ZOOM;
  zoomFromInput = applyingZoom(
    () => zoom,
    (next, point) => {
      if (state.view?.onShow !== true) {
        return;
      }
      stopKeeping();
      if (now.following.leave()) {
        tell({ kind: TO_READER.unfollowed });
      }
      if (zoom === NATURAL_ZOOM) {
        natural = parseFloat(view.getComputedStyle(body).zoom) || NATURAL_ZOOM;
      }
      const at = Math.max(0, Math.min(point.clientY, view.innerHeight));
      keepingPlace(
        placeToKeep(page, holders?.selector ?? "", null, at),
        view,
        () => {
          if (next === NATURAL_ZOOM) {
            body.style.setProperty("zoom", originalZoom, originalPriority);
          } else {
            body.style.setProperty("zoom", String(natural * next), "important");
          }
        },
        at,
      );
      zoom = next;
      relaid();
    },
  );
  listenForZoom(page, zoomFromInput, "all");
}

// Whether the page paints a background of its own may change after it was parsed: each of its
// stylesheets arriving, or failing to, the frame made narrower or wider, or the colour scheme
// turned, as the page's own media rules may tell. Each is decided again as its event comes, so
// that infonium's canvas does not stay over the page's own colours, nor white behind light words.
function canvasKept(now: Shown): void {
  const paint = () => now.writtenPage.paintCanvas();
  const sheetCame = ({ target }: Event) => {
    if (target instanceof view.HTMLLinkElement || target instanceof view.HTMLStyleElement) {
      paint();
    }
  };
  if (page.readyState !== LOADED) {
    page.addEventListener("load", sheetCame, true);
    page.addEventListener("error", sheetCame, true);
    view.addEventListener("load", paint, { once: true });
  }
  view.addEventListener("resize", paint);
  view.matchMedia(DARK_SCHEME).addEventListener("change", paint);
}

function begin(asked: PageState): Shown {
  const writtenPage = new WrittenPage(page, view, asked.app.glows);
  const now: Shown = {
    writtenPage,
    highlights: new PageHighlights(writtenPage),
    selection: new PageSelection(page, view, selectable, {
      selected: (spans, end) => tell({ kind: TO_READER.selected, spans, end }),
      unselected: () => tell({ kind: TO_READER.unselected }),
      pressed: (highlight) => tell({ kind: TO_READER.pressed, highlight }),
    }),
    following: new PassageFollowing(view, roomNow, () => tell({ kind: TO_READER.unfollowed })),
  };
  zoomPage(now, relaidOut(now));
  canvasKept(now);
  return now;
}

// Shows what the reader asked for: each of writing, pointing and drawing where what it depends on
// has changed, in that order, since writing a block replaces the words drawn in it. Off show, the
// page shows no passage pointed at, follows none and hands over no selection, and draws nothing
// until it comes on show again.
function showAsked(asked: PageState, changed: Set<StatePart>): void {
  const now = shown ?? begin(asked);
  shown = now;
  if (changed.has("app")) {
    now.writtenPage.glowIn(asked.app.glows);
  }
  if (changed.has("document")) {
    holders = holdersOf(page, asked.document);
    now.writtenPage.forgetWords();
  }
  const { onShow } = asked.view;
  const cameOnShow = onShow && !wasOnShow;
  wasOnShow = onShow;
  if (!onShow) {
    now.writtenPage.unmark();
    now.following.follow(undefined);
    now.selection.letGo();
    shownAct = undefined;
    return;
  }
  if (!asked.highlights.handed) {
    now.selection.letGo();
  }
  const shows = (...parts: StatePart[]) => cameOnShow || parts.some((part) => changed.has(part));
  if (shows("document", "writing", "pointed")) {
    write(now, asked);
  }
  if (shows("document", "writing", "pointed")) {
    point(now, asked);
  } else if (changed.has("view")) {
    // A room told anew, as the frame's size changed, while a passage is followed.
    now.following.bringAgain();
  }
  if (shows("document", "writing", "highlights")) {
    draw(now, asked);
  }
}

// Shows what was asked once the page is parsed, and says so, whatever came of it.
function settle(): void {
  const number = unsettledNumber;
  if (!parsed || number === undefined || !isWhole(state)) {
    return;
  }
  const changed = unsettled;
  unsettled = new Set();
  unsettledNumber = undefined;
  try {
    showAsked(state, changed);
  } finally {
    tell({ kind: TO_READER.shown, state: number });
  }
}

function take(change: StateChange): void {
  for (const part of STATE_PARTS) {
    if (part in change) {
      Object.assign(state, { [part]: change[part] });
      unsettled.add(part);
    }
  }
  if (change.writing !== undefined) {
    written = new Map(
      change.writing.translation.map(([number, block]) => [number, writtenOf(block)]),
    );
  }
  unsettledNumber = change.number;
  settle();
}

// Where the reader stands in the page: at the line at the top of what the frame shows, looked
// for in the article, not in what a page keeps beside it or over it: in the first element that
// stands for a block to reach down into what is shown, but for one held there, as a heading may
// be, or, as a figure may stand before it there or nothing but its foot be shown, in the nearest
// element around it that reaches above what is shown and has a line there.
function standingNow(): Standing | undefined {
  let around: Element | null =
    holders?.ordered.find(
      (holder) => holder.getBoundingClientRect().bottom > 0 && !standsHeld(holder),
    ) ?? null;
  for (; around !== null; around = around.parentElement) {
    const reachesAbove = around.getBoundingClientRect().top <= 0 || around.parentElement === null;
    const standing = reachesAbove ? standingInText(around, 0, view) : undefined;
    if (standing !== undefined) {
      return standing;
    }
  }
  return undefined;
}

function stopKeeping(): void {
  keeping?.abort();
  keeping = undefined;
}

// Takes where the reader stands, as the reader's width is about to change, and puts the reader
// back there whenever the frame changes its size, and once more after the page is laid out at
// it, until the reader says the keeping is over or the reader moves in the page. A reader who has
// not moved since their place was last kept is kept at that very place. Says whether the place
// is kept.
function stand(): boolean {
  stopKeeping();
  const standing =
    shown === undefined || state.view?.onShow !== true
      ? undefined
      : kept?.holds()
        ? kept
        : standingNow();
  kept = standing;
  if (standing === undefined) {
    return false;
  }
  const own = new AbortController();
  keeping = own;
  view.addEventListener(
    "resize",
    () => {
      standing.putBack();
      requestAnimationFrame(() => own.signal.aborted || standing.putBack());
    },
    { signal: own.signal },
  );
  return true;
}

function heard(data: unknown): void {
  const told = toldByReader(data);
  switch (told?.kind) {
    case TO_PAGE.state:
      take(told);
      break;
    case TO_PAGE.zoom:
      zoomFromInput?.(told.factor, told.point, told.continuing);
      break;
    case TO_PAGE.stand:
      tell({ kind: TO_READER.standing, held: stand() });
      break;
    case TO_PAGE.putBack:
      if (keeping !== undefined) {
        kept?.putBack();
      }
      break;
    case TO_PAGE.stood:
      stopKeeping();
      break;
    case TO_PAGE.unselect:
      shown?.selection.clear();
      break;
    case TO_PAGE.watchPointer:
      page.addEventListener("pointermove", entered);
      page.addEventListener("pointerup", entered);
      break;
    case TO_PAGE.moved:
      shown?.following.leave();
      break;
    case undefined:
      break;
  }
}

guardLinks(page, () => state.app?.origin);

// Crossing between processes can miss both pointerleave on the parent and pointerenter
// here on a second visit. A drag from the column can also end here, so wait until
// the buttons are up and report the release even if the mouse then stays still.
function entered(event: PointerEvent): void {
  if (event.pointerType === "mouse" && !event.buttons) {
    page.removeEventListener("pointermove", entered);
    page.removeEventListener("pointerup", entered);
    tell({ kind: TO_READER.entered });
  }
}

// The reader can dismiss a preview while the page has focus, without seeing the keys typed.
page.addEventListener("keydown", (event) => {
  if (dismissesPreview(event)) {
    tell({ kind: TO_READER.dismissPreview });
  }
});

// The reader's input in the page ends the keeping of the reader's place and the following of a
// passage, and is told the reader, who hears it as input in its own window.
const toldAt = new Map<ReaderInput, number>();
for (const kind of READER_INPUT) {
  page.addEventListener(
    kind,
    (event) => {
      stopKeeping();
      if (shown?.following.leave() === true) {
        tell({ kind: TO_READER.unfollowed });
      }
      const last = toldAt.get(kind);
      if (STREAMED.has(kind) && last !== undefined && event.timeStamp - last < STREAM_TOLD_EVERY) {
        return;
      }
      toldAt.set(kind, event.timeStamp);
      tell({ kind: TO_READER.input, input: kind });
    },
    { capture: true, passive: true },
  );
}

// The browser keeps the page whole where the app it stands in is left, for the reader to come
// back to; it is gone only where it is not kept.
view.addEventListener("pagehide", ({ persisted }) => {
  if (!persisted) {
    tell({ kind: TO_READER.left });
  }
});

if (!parsed) {
  page.addEventListener(
    "DOMContentLoaded",
    () => {
      parsed = true;
      settle();
    },
    { once: true },
  );
}

// The reader's answer is taken from the frame's parent alone, once: the port it carries is the
// only way anything reaches the agent after it.
view.addEventListener("message", (event) => {
  const [given] = event.ports;
  const answered = event.source === parent && isAnswer(event.data) && given !== undefined;
  if (port !== undefined || !answered) {
    return;
  }
  port = given;
  port.onmessage = ({ data }) => heard(data);
});

const hello: Hello = {
  kind: HELLO,
  item: page.documentElement.getAttribute(PAGE_ATTRIBUTE),
};
parent.postMessage(hello, ANY_ORIGIN);
