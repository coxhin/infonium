import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  readEntry,
  readPageBlocks,
  Refused,
  type Anchor,
  type Block,
  type PageBlocks,
} from "./client";
import { OPENING_ORIGINAL, ORIGINAL } from "./commonwords";
import { pageFrame } from "./framehearing";
import {
  bringIntoFrame,
  bringReaderToTop,
  keepingPlace,
  placeToKeep,
  useFrameHeight,
  usePassageFollowed,
} from "./frameroom";
import { FrameHighlights } from "./framehighlights";
import { useFrameSelection } from "./frameselection";
import { useLoaded } from "./loading";
import type { Marked } from "./marking";
import { standingInText, standsHeld, useStandingTold } from "./placekeeping";
import {
  FramedPage,
  guardLinks,
  holderOf,
  holdersOf,
  selectorOf,
  writeBlocks,
  type PointedPlace,
} from "./pagewriter";
import type { Setting } from "./setting";
import type { Pointed, ViewContext } from "./views";
import { useWords, wordsNow, type Words } from "./words";
import "./webpage.css";

// Why the page cannot be shown, or a passage in it, said as it is found.
const UNPLACED: Words = {
  zh: "这段引文所在的段落在原件里没有单独的位置，标不出来；请到「文本」里看。",
  en:
    "The paragraph of this citation has no place of its own in the original, so it cannot be " +
    "marked here; see it in “Text”.",
};
const UNREACHED: Words = {
  zh: "没有取到原件的页面，连接失败或被拒绝了",
  en: "The original page did not arrive: the connection failed or was refused",
};
const EMPTY: Words = { zh: "原件的页面是空的", en: "The original page is empty" };
const OTHER_PAGE: Words = {
  zh: "取回的不是这一篇的原件页面",
  en: "What came back is not this item's original page",
};
// What the frame holds in place of the page, quoted after the reason.
const HELD: Words<(said: string) => string> = {
  zh: (said) => `：「${said}」`,
  en: (said) => `: “${said}”`,
};
const REPLACED: Words = {
  zh: "原件的页面被别的内容换掉了",
  en: "The original page was replaced by something else",
};
const UNOPENED: Words<(reason: string) => string> = {
  zh: (reason) => `原件打不开：${reason}`,
  en: (reason) => `The original could not be opened: ${reason}`,
};
// Said after the reason the page cannot be shown.
const WHOLE_IN_TEXT: Words = {
  zh: "。「文本」里有这一篇的全部内容。",
  en: ". “Text” has all of this item.",
};
// How many of the blocks have no element of their own in the page, and of the reader's
// highlights run through them, as the note above the page tells it.
type Unplaced = { total: number; unplaced: number; translated: boolean; marked: number };
const ALL_PLACED: Words<(total: number) => ReactNode> = {
  zh: (total) => <>本文 {total} 段在原件里都有自己的位置。</>,
  en: (total) =>
    total === 1 ? (
      <>The paragraph of this item has a place of its own in the original.</>
    ) : (
      <>All {total} paragraphs of this item have a place of their own in the original.</>
    ),
};
const SOME_UNPLACED: Words<(counts: Unplaced) => ReactNode> = {
  zh: ({ total, unplaced, translated, marked }) => (
    <>
      本文 {total} 段中有 {unplaced} 段在原件里没有单独的位置，按网页原样显示
      {translated && "，不换成译文"}；「文本」里有全部 {total} 段。
      {marked > 0 && `你的高亮中有 ${marked} 处落在这些段里，这里标不出，「文本」里有。`}
    </>
  ),
  en: ({ total, unplaced, translated, marked }) => {
    const these = unplaced === 1 ? "this paragraph" : "these paragraphs";
    return (
      <>
        {total === 1
          ? "The paragraph of this item has no place of its own in the original, and is shown as " +
            "the web page has it"
          : unplaced === 1
            ? `1 of the ${total} paragraphs of this item has no place of its own in the original, ` +
              "and is shown as the web page has it"
            : `${unplaced} of the ${total} paragraphs of this item have no place of their own in ` +
              "the original, and are shown as the web page has them"}
        {translated && ", untranslated"}; “Text” has {total === 1 ? "it" : `all ${total}`}.
        {marked === 1 &&
          ` 1 of your highlights lies in ${these} and cannot be marked here; “Text” has it.`}
        {marked > 1 &&
          ` ${marked} of your highlights lie in ${these} and cannot be marked here; ` +
            "“Text” has them."}
      </>
    );
  },
};
const ABOUT_BLANK = "about:blank";
// The state of a document whose HTML is still being parsed.
const PARSING = "loading";
// The state of a document whose stylesheets, pictures and frames have all arrived.
const LOADED = "complete";
// How much of what the frame holds in place of the page is quoted in the reason.
const QUOTED_LENGTH = 80;
// How often the service is asked whether it can be reached while the frame holds nothing; how
// many times in a row it is not reached before the page is said not to have arrived, as a phone
// may lose one request on the way; and how long the frame is waited for, while the service can
// be reached, before its page is asked for again, once, and then before it is said not to have
// arrived.
const FRAME_PATIENCE_MS = 5_000;
const FRAME_UNREACHED_TIMES = 2;
const FRAME_ASKED_AGAIN_MS = 20_000;

type Lookup = { found: true; place: PointedPlace } | { found: false; reason: string };

// Where a passage stands in the page: the element that stands for its block, whole, or the
// anchor's words where the element holds the block's text and they are found in it.
function pointedPlaceOf(
  framed: FramedPage,
  pageBlocks: PageBlocks,
  blocks: Block[],
  anchor: Anchor,
): Lookup {
  const page = framed.document;
  const block = blocks[anchor.block_number];
  const holder = holderOf(page, pageBlocks, blocks, anchor.block_number);
  if (block === undefined || holder === null) {
    return { found: false, reason: wordsNow(UNPLACED) };
  }
  const words =
    block.kind !== "table" && framed.holdsSource(holder)
      ? framed.wordsOf(holder, block.text).wordsOf({ start: anchor.start, end: anchor.end })
      : null;
  const whole = page.createRange();
  whole.selectNodeContents(holder);
  return {
    found: true,
    place: { holder, selector: selectorOf(pageBlocks, holder), passage: words ?? whole },
  };
}

// What the frame holds: nothing yet, this item's page, or something else, said as the reason
// the page cannot be shown. Once its loading has ended, a frame that holds nothing yet holds
// nothing it will show.
type Holding =
  | { kind: "nothing" }
  | { kind: "page"; page: Document; view: Window & typeof globalThis }
  | { kind: "other"; reason: string };

function holdingOf(
  frame: HTMLIFrameElement,
  attribute: string,
  itemId: string,
  ended: boolean,
): Holding {
  const page = frame.contentDocument;
  const view = frame.contentWindow;
  // A document the app cannot reach is the browser's own page of a failed load.
  if (page === null || view === null) {
    return ended ? { kind: "other", reason: wordsNow(UNREACHED) } : { kind: "nothing" };
  }
  const root = page.documentElement;
  if (page.URL === ABOUT_BLANK || root === null) {
    return ended ? { kind: "other", reason: wordsNow(EMPTY) } : { kind: "nothing" };
  }
  if (root.getAttribute(attribute) === itemId) {
    return { kind: "page", page, view: view as Window & typeof globalThis };
  }
  const said = (page.title || root.textContent || "").trim().slice(0, QUOTED_LENGTH);
  const reason = wordsNow(OTHER_PAGE);
  return { kind: "other", reason: said === "" ? reason : reason + wordsNow(HELD)(said) };
}

// The highlights that run through a block that has no element of its own in the page, and so
// cannot be drawn there whole.
function unplacedCount(marked: Marked[], placed: number[]): number {
  const known = new Set(placed);
  return marked.filter((highlight) =>
    highlight.anchors.some((anchor) => !known.has(anchor.block_number)),
  ).length;
}

function UnplacedNote({
  total,
  placed,
  marked,
  setting,
}: {
  total: number;
  placed: number;
  marked: number;
  setting: Setting;
}) {
  const say = useWords();
  const unplaced = total - placed;
  return (
    <p className="webpage-note">
      {unplaced === 0
        ? say(ALL_PLACED)(total)
        : say(SOME_UNPLACED)({ total, unplaced, translated: setting !== "source", marked })}
    </p>
  );
}

// A web article as the page it was read from, kept and inert, in the frame: in its source, its
// translation in the place of each block's text, or each block followed by its translation. A
// passage pointed at glows and is brought into view in the frame, and one whose blocks have no
// element of their own in the page is said to be lost. The reader's highlights are drawn in
// the page, and what the reader selects or presses in it is handed over. The frame shows
// nothing but this item's page: anything else it comes to hold is a failure, said in its place.
export function WebpageView({
  entry,
  itemDocument,
  setting,
  translation,
  pointed,
  marking,
  onShow,
  onLost,
}: ViewContext) {
  const say = useWords();
  const pageBlocks = useLoaded(() => readPageBlocks(entry.id), entry.id);
  const frame = useRef<HTMLIFrameElement>(null);
  const [framed, setFramed] = useState<FramedPage>();
  const [highlights, setHighlights] = useState<FrameHighlights>();
  // Counts the times something changed what the reader may see of the page's words after it was
  // parsed: its stylesheets and pictures all arriving, a details element opened or closed, the
  // page's window made narrower or wider, as its own media rules may tell; so that its words
  // are found and drawn again.
  const [laidOut, setLaidOut] = useState(0);
  const [failure, setFailure] = useState<string>();
  const height = useFrameHeight(frame, onShow && pageBlocks.state === "ready");
  const following = usePassageFollowed(frame, framed?.view, onShow);
  const blocks = itemDocument.blocks;
  const ready = pageBlocks.state === "ready" ? pageBlocks.value : undefined;
  const failed = pageBlocks.state === "failed" ? pageBlocks.reason : failure;
  // The act of pointing last brought into view, so that it is brought into view once, and
  // again when the view comes on show again.
  const shownPointing = useRef<Pointed>(undefined);
  const settled = useRef<Document>(undefined);
  // Counted once for each change of the highlights, not at each drawing of the view, which
  // happens at every step of a scroll while a selection is handed over.
  const unplaced = useMemo(
    () => (ready === undefined ? 0 : unplacedCount(marking.marked, ready.placed)),
    [marking.marked, ready],
  );
  const holders = useMemo(
    () =>
      framed === undefined || ready === undefined ? undefined : holdersOf(framed.document, ready),
    [framed, ready],
  );
  useStandingTold(onShow && framed !== undefined, () => {
    // The line at the top of what the frame shows is looked for in the article, not in what a page
    // keeps beside it or over it: in the first element that stands for a block to reach down into
    // what is shown, but for one held there, as a heading may be, or, as a figure may stand before
    // it there or nothing but its foot be shown, in the nearest element around it that reaches above
    // what is shown and has a line there.
    let around: Element | null =
      holders?.ordered.find(
        (holder) => holder.getBoundingClientRect().bottom > 0 && !standsHeld(holder),
      ) ?? null;
    for (; framed !== undefined && around !== null; around = around.parentElement) {
      const reachesAbove = around.getBoundingClientRect().top <= 0 || around.parentElement === null;
      const standing = reachesAbove ? standingInText(around, 0, framed.view) : undefined;
      if (standing !== undefined) {
        return standing;
      }
    }
    return undefined;
  });
  const selection = useFrameSelection(
    frame,
    framed,
    highlights,
    holders,
    itemDocument,
    marking,
    onShow,
  );

  // Takes what the frame holds once it holds something: the page is guarded from the moment
  // its document can be reached, before anything in it can be clicked; it is shown, written
  // into and pointed into once it is parsed whole, since a page that arrives in parts holds
  // only some of its blocks before then; and from the moment it is left, it is a failure.
  function settle(ended: boolean): boolean {
    const element = frame.current;
    if (element === null || ready === undefined) {
      return false;
    }
    const holding = holdingOf(element, ready.page_attribute, entry.id, ended);
    switch (holding.kind) {
      case "nothing":
        return false;
      case "other":
        setFailure(holding.reason);
        return true;
      case "page":
        if (settled.current === undefined) {
          settled.current = holding.page;
          guardLinks(holding.page);
          const { page, view } = holding;
          view.addEventListener("pagehide", ({ persisted }) => {
            // The browser keeps the page whole where the app it stands in is left, for the reader
            // to come back to; it is gone only where it is not kept.
            if (!persisted) {
              setFailure(wordsNow(REPLACED));
            }
          });
          const parsed = () => {
            const shown = new FramedPage(page, view);
            setFramed(shown);
            setHighlights(new FrameHighlights(shown));
            let relaying = 0;
            function relaid() {
              if (relaying === 0) {
                relaying = requestAnimationFrame(() => {
                  relaying = 0;
                  shown.forgetWords();
                  setLaidOut((times) => times + 1);
                });
              }
            }
            if (page.readyState !== LOADED) {
              view.addEventListener("load", relaid, { once: true });
            }
            page.addEventListener("toggle", relaid, true);
            view.addEventListener("resize", relaid);
          };
          if (page.readyState === PARSING) {
            page.addEventListener("DOMContentLoaded", parsed, { once: true });
          } else {
            parsed();
          }
        } else if (settled.current !== holding.page) {
          setFailure(wordsNow(REPLACED));
        }
        return true;
    }
  }

  // The frame's document is looked for at every frame the browser draws until it is there, so
  // that it is guarded before it is first drawn.
  useEffect(() => {
    if (ready === undefined) {
      return;
    }
    let looking = 0;
    function look() {
      if (!settle(false)) {
        looking = requestAnimationFrame(look);
      }
    }
    look();
    return () => cancelAnimationFrame(looking);
  }, [ready]);

  // Safari's engine tells nothing of a frame whose page did not arrive: the frame keeps its empty
  // document, and no end of its loading is told. So while the frame holds nothing, the service
  // is asked every few seconds whether it can be reached, one request at a time. Where it is not
  // reached, the page did not arrive, as other browsers tell at once. Where it is, the page, which
  // may have been lost on the way, is asked for again after a while, once; and where it still
  // does not come, it is said not to have arrived. The frame is looked at before each request,
  // as it is at every frame drawn, since a tab out of sight draws none.
  useEffect(() => {
    if (ready === undefined || failure !== undefined) {
      return;
    }
    let live = true;
    let since = Date.now();
    let askedAgain = false;
    let asked = false;
    let unreached = 0;
    const asking = setInterval(() => {
      if (settled.current !== undefined || settle(false)) {
        clearInterval(asking);
        return;
      }
      if (asked) {
        return;
      }
      asked = true;
      readEntry(entry.id)
        .then(
          () => {
            unreached = 0;
            const element = frame.current;
            const waited = Date.now() - since;
            if (
              !live ||
              settled.current !== undefined ||
              element === null ||
              waited < FRAME_ASKED_AGAIN_MS
            ) {
              return;
            }
            if (askedAgain) {
              setFailure(wordsNow(UNREACHED));
              return;
            }
            askedAgain = true;
            since = Date.now();
            // Setting the frame's address again asks for its page again.
            element.src = element.src;
          },
          (error: unknown) => {
            // A request that was answered, by the service or a gateway before it, tells that the
            // way to the service holds; one that reached nothing tells that the page could not
            // have arrived either.
            unreached = error instanceof Refused ? 0 : unreached + 1;
            if (live && settled.current === undefined && unreached >= FRAME_UNREACHED_TIMES) {
              setFailure(wordsNow(UNREACHED));
            }
          },
        )
        .finally(() => {
          asked = false;
        });
    }, FRAME_PATIENCE_MS);
    return () => {
      live = false;
      clearInterval(asking);
    };
  }, [ready, failure, entry.id]);

  // Once the frame has its height, so that the window has the room to scroll to it.
  const measured = height !== undefined;
  useLayoutEffect(() => {
    if (onShow && measured && frame.current !== null) {
      bringReaderToTop(frame.current);
    }
  }, [onShow, measured]);

  useLayoutEffect(() => {
    if (framed !== undefined && ready !== undefined && onShow) {
      const holder =
        pointed === undefined
          ? null
          : holderOf(framed.document, ready, blocks, pointed.anchors[0].block_number);
      const holders = `[${ready.block_attribute}], [${ready.cell_attribute}]`;
      // A selection in an element that is written anew no longer holds the words it was made
      // of, so it is let go.
      const selected = new Set(selection.selectedHolders());
      keepingPlace(placeToKeep(framed.document, holders, holder), framed.view, () => {
        const changed = writeBlocks(
          framed,
          ready,
          blocks,
          setting,
          translation.blocks,
          translation.lang,
        );
        if (changed.some((element) => selected.has(element))) {
          selection.letGo();
        }
      });
    }
  }, [framed, ready, blocks, setting, translation.blocks, translation.lang, onShow, pointed]);

  useLayoutEffect(() => {
    const first = shownPointing.current !== pointed;
    if (!onShow || pointed === undefined) {
      framed?.unmark();
      following.follow(undefined);
      shownPointing.current = undefined;
      return;
    }
    if (failed !== undefined) {
      if (first) {
        onLost(wordsNow(UNOPENED)(failed));
        shownPointing.current = pointed;
      }
      return;
    }
    if (framed === undefined || ready === undefined || frame.current === null) {
      return;
    }
    // Each anchor is marked where its block has an element; the passage is lost only where
    // none has.
    const lookups = pointed.anchors.map((anchor) => pointedPlaceOf(framed, ready, blocks, anchor));
    const places = lookups.flatMap((lookup) => (lookup.found ? [lookup.place] : []));
    const start = places[0];
    if (start === undefined) {
      framed.unmark();
      following.follow(undefined);
      if (first) {
        onLost(lookups.find((lookup) => !lookup.found)?.reason ?? wordsNow(UNPLACED));
      }
    } else {
      framed.mark(places, first);
      if (first) {
        bringIntoFrame(frame.current, framed.view, start.passage);
        following.follow(start.passage);
      } else {
        following.renew(start.passage);
      }
    }
    shownPointing.current = pointed;
  }, [framed, ready, failed, blocks, pointed, onShow, setting, translation.blocks, laidOut]);

  // Drawn after the blocks are written, since writing a block replaces the words drawn in it.
  useLayoutEffect(() => {
    if (highlights !== undefined && holders !== undefined && onShow) {
      highlights.draw(holders, blocks, marking.marked, marking.opened);
    }
  }, [
    highlights,
    holders,
    blocks,
    setting,
    translation.blocks,
    onShow,
    marking.marked,
    marking.opened,
    laidOut,
  ]);

  if (failed !== undefined) {
    return (
      <p className="status failed webpage-failed">
        {say(UNOPENED)(failed)}
        {say(WHOLE_IN_TEXT)}
      </p>
    );
  }
  if (ready === undefined) {
    return <p className="status webpage-loading">{say(OPENING_ORIGINAL)}</p>;
  }
  return (
    <div className="webpage">
      <UnplacedNote
        total={blocks.length}
        placed={ready.placed.length}
        marked={unplaced}
        setting={setting}
      />
      {framed === undefined && (
        <p className="status webpage-loading webpage-waiting">{say(OPENING_ORIGINAL)}</p>
      )}
      <iframe
        ref={frame}
        className="webpage-frame"
        {...pageFrame(entry.id)}
        title={say(ORIGINAL)}
        // Nothing of the frame is drawn until it is known to hold this item's page.
        style={{ height, visibility: framed === undefined ? "hidden" : undefined }}
        onLoad={() => settle(true)}
      />
    </div>
  );
}
