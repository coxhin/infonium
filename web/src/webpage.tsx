import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { readPageBlocks } from "./client";
import { OPENING_ORIGINAL, ORIGINAL } from "./commonwords";
import { useFrameArrival } from "./framearrival";
import { bringReaderToTop, useFrameHeight } from "./frameroom";
import { useLoaded } from "./loading";
import { NO_MARKING, type Marked } from "./marking";
import type { PageState } from "./pagemessages";
import { PageTalk, readerGlows, writtenTranslation } from "./pagetalk";
import { useStandingTold } from "./placekeeping";
import type { Setting } from "./setting";
import type { Pointed, ViewContext } from "./views";
import { useWords, wordsNow, type Words } from "./words";
import "./webpage.css";

// What the frame lets the page do: run the one script the service lets run, and open a link in a
// tab of its own; never share the reader's origin.
const SEALED = "allow-scripts allow-popups allow-popups-to-escape-sandbox";

// Why the page cannot be shown, or a passage in it, said as it is found.
const UNPLACED: Words = {
  zh: "这段引文所在的段落在原件里没有单独的位置，标不出来；请到「文本」里看。",
  en:
    "The paragraph of this citation has no place of its own in the original, so it cannot be " +
    "marked here; see it in “Text”.",
};
// Said wherever the frame comes to hold nothing of the item's page: a connection refused, a
// gateway's or a browser's page of an error, a blank page. Which one it was the reader cannot
// tell, as Chrome fires the frame's load for its own page of an error and Safari fires none.
const UNREACHED: Words = {
  zh: "没有取到原件的页面",
  en: "The original page did not arrive",
};
const OTHER_PAGE: Words = {
  zh: "取回的不是这一篇的原件页面",
  en: "What came back is not this item's original page",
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

// Each act of pointing is told the page by a number of its own.
const acts = {
  count: 0,
  next(): number {
    this.count += 1;
    return this.count;
  },
};

// The passage pointed at as the page is told of it, by the number of a new act of pointing.
function toldPointing(pointed: Pointed | undefined): PageState["pointed"] {
  return pointed === undefined
    ? null
    : {
        act: acts.next(),
        spans: pointed.anchors.map((anchor) => ({
          block: anchor.block_number,
          start: anchor.start,
          end: anchor.end,
        })),
      };
}

// A web article as the page it was read from, kept and inert, in the frame: in its source, its
// translation in the place of each block's text, or each block followed by its translation. A
// passage pointed at glows and is brought into view in the frame, and one whose blocks have no
// element of their own in the page is said to be lost. The reader's highlights are drawn in
// the page, and what the reader selects or presses in it is handed over. The page's origin is
// one of its own, which the reader cannot reach into: all of this the page's agent does, as the
// reader tells it (pagetalk.ts). The frame shows nothing but this item's page, and nothing of it
// until the page has shown what it is asked: anything else it comes to hold is a failure, said
// in its place.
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
  // How many times the page was asked for afresh, as the view came on show again after a failure.
  const [tries, setTries] = useState(0);
  const pageBlocks = useLoaded(() => readPageBlocks(entry.id), `${entry.id} ${tries}`);
  const frame = useRef<HTMLIFrameElement>(null);
  const [failure, setFailure] = useState<string>();
  // The page asked for again, at an address of its own whose pass is new.
  const [askedAgainAt, setAskedAgainAt] = useState<{ itemId: string; address: string }>();
  const askedAgain = useRef(false);
  const [revealed, setRevealed] = useState(false);
  const height = useFrameHeight(frame, onShow && pageBlocks.state === "ready");
  const blocks = itemDocument.blocks;
  const ready = pageBlocks.state === "ready" ? pageBlocks.value : undefined;
  const failed = pageBlocks.state === "failed" ? pageBlocks.reason : failure;
  const address =
    askedAgainAt?.itemId === entry.id ? askedAgainAt.address : ready?.address;
  const handing = onShow && marking !== NO_MARKING;
  const latestLost = useRef(onLost);
  latestLost.current = onLost;
  const [talk] = useState(
    () =>
      new PageTalk(
        { itemId: entry.id, blocks, marking, handing },
        {
          onRevealed: () => setRevealed(true),
          onFailed: (why) => setFailure(wordsNow(why === "other" ? OTHER_PAGE : REPLACED)),
          onLost: () => latestLost.current(wordsNow(UNPLACED)),
        },
      ),
  );
  // The act of pointing whose passage was said to be lost for want of a page, so that it is said
  // once, and again when the view comes on show again.
  const lostPointing = useRef<Pointed>(undefined);
  // Counted once for each change of the highlights, not at each drawing of the view, which
  // happens at every step of a scroll while a selection is handed over.
  const unplaced = useMemo(
    () => (ready === undefined ? 0 : unplacedCount(marking.marked, ready.placed)),
    [marking.marked, ready],
  );
  // What the page is told to show, part by part, each part made anew only when what it holds
  // changes, so that the page is told of it only then.
  const app = useMemo(() => ({ origin: location.origin, glows: readerGlows() }), []);
  const placed = useMemo(
    () =>
      ready === undefined
        ? undefined
        : {
            id: itemDocument.id,
            blocks,
            block_attribute: ready.block_attribute,
            cell_attribute: ready.cell_attribute,
            placed: ready.placed,
          },
    [itemDocument.id, blocks, ready],
  );
  const writing = useMemo(
    () => ({
      setting,
      translation: writtenTranslation(blocks, translation.blocks),
      lang: translation.lang ?? null,
    }),
    [setting, blocks, translation.blocks, translation.lang],
  );
  const highlights = useMemo(
    () => ({ marked: marking.marked, opened: marking.opened ?? null, handed: handing }),
    [marking.marked, marking.opened, handing],
  );
  // The passage pointed at as the page was last told of it. It is made anew, with a new act's
  // number, once the view is drawn with another passage pointed at, and not while the view is
  // drawn, as a drawing may be made twice or thrown away.
  const pointing = useRef<{ of: Pointed | undefined; told: PageState["pointed"] }>({
    of: undefined,
    told: null,
  });

  useEffect(() => {
    talk.begin();
    return () => talk.end();
  }, [talk]);

  useEffect(
    () => (onShow && revealed ? talk.listenForFrameZoom() : undefined),
    [talk, onShow, revealed, address],
  );

  // Each address the frame is given is a new page asked for, whose agent says hello anew.
  useLayoutEffect(() => {
    if (address !== undefined && failure === undefined && frame.current !== null) {
      talk.expect(frame.current);
    }
  }, [talk, address, failure]);

  useLayoutEffect(() => {
    talk.update({ itemId: entry.id, blocks, marking, handing });
    if (pointing.current.of !== pointed) {
      pointing.current = { of: pointed, told: toldPointing(pointed) };
    }
    if (placed !== undefined) {
      const parts: Omit<PageState, "view"> = {
        app,
        document: placed,
        writing,
        highlights,
        pointed: pointing.current.told,
      };
      talk.show(parts, onShow);
    }
  });

  useStandingTold(onShow, () => talk.stand());

  // The page is asked for again, once, at a new address, as the pass of the one it was asked for
  // at may have ended; past that, it did not arrive. Within the hour that a pass is given for,
  // the new address is the one the frame holds, which is set on the frame again, as that asks
  // for its page again and an address given to the frame unchanged does not.
  function askAgain() {
    askedAgain.current = true;
    readPageBlocks(entry.id).then(
      (fresh) => {
        const element = frame.current;
        if (element !== null && element.src === new URL(fresh.address, location.href).href) {
          element.src = fresh.address;
        }
        setAskedAgainAt({ itemId: entry.id, address: fresh.address });
      },
      () => setFailure(wordsNow(UNREACHED)),
    );
  }

  // Safari's engine tells nothing of a frame whose page did not arrive, so its arrival is watched.
  useFrameArrival(
    ready !== undefined && failure === undefined,
    entry.id,
    frame,
    () => talk.arrived(),
    askAgain,
    () => setFailure(wordsNow(UNREACHED)),
  );

  // Once the frame has its height, so that the window has the room to scroll to it.
  const measured = height !== undefined;
  useLayoutEffect(() => {
    if (onShow && measured && frame.current !== null) {
      bringReaderToTop(frame.current);
    }
  }, [onShow, measured]);

  // A failure is not kept: the view on show again asks for the page afresh, as what failed, a
  // connection or a pass, may hold no longer.
  const onShowBefore = useRef(onShow);
  useLayoutEffect(() => {
    const cameOnShow = onShow && !onShowBefore.current;
    onShowBefore.current = onShow;
    if (cameOnShow && failed !== undefined) {
      askedAgain.current = false;
      setAskedAgainAt(undefined);
      setFailure(undefined);
      setRevealed(false);
      setTries((count) => count + 1);
    }
  }, [onShow, failed]);

  // A passage pointed at while the page cannot be shown is lost, said once for each act of
  // pointing, and again when the view comes on show again.
  useLayoutEffect(() => {
    if (!onShow || pointed === undefined) {
      lostPointing.current = undefined;
    } else if (failed !== undefined && lostPointing.current !== pointed) {
      lostPointing.current = pointed;
      onLost(wordsNow(UNOPENED)(failed));
    }
  }, [failed, pointed, onShow]);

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
      {!revealed && (
        <p className="status webpage-loading webpage-waiting">{say(OPENING_ORIGINAL)}</p>
      )}
      <iframe
        ref={frame}
        className="webpage-frame"
        src={address}
        sandbox={SEALED}
        title={say(ORIGINAL)}
        // Nothing of the frame is drawn until the page in it has shown what it is asked
        // (pagetalk.ts), which sets the frame's visibility.
        style={{ height }}
        // Just after the frame appears, Chrome can send the press to the iframe element
        // and take focus straight back from the page. Give the page the keyboard for
        // native scrolling. Presses delivered inside the page never reach this handler.
        onMouseDown={(event) => {
          if (event.button === 0) {
            event.preventDefault();
            event.currentTarget.focus({ preventScroll: true });
          }
        }}
        onLoad={() =>
          talk.loaded(() =>
            askedAgain.current ? setFailure(wordsNow(UNREACHED)) : askAgain(),
          )
        }
      />
    </div>
  );
}
