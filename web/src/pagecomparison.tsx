import {
  createContext,
  useCallback,
  useContext,
  useLayoutEffect,
  useMemo,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { percent, type Box } from "./areas";
import type { PagePlace } from "./client";
import { useComparisonLayout } from "./comparisonpanel";
import {
  characterUnder,
  lightSentences,
  sentenceAt,
  sentenceRange,
  type Match,
  type Paragraph,
} from "./comparisontext";
import { nearestLine, type PageText } from "./pagelines";
import { HOLD } from "./pageselecting";
import { scrollerOf, uncovered } from "./scrolling";
import "./pagecomparison.css";

type Comparison = {
  match?: Match;
  paragraph?: Paragraph;
  check?: (match: Match) => void;
};
export const Comparing = createContext<Comparison>({});

type Paragraphs = ReadonlyMap<number, Paragraph>;
const AREA = ".area[data-block-translated]";
const DOUBLE_PRESS = 250;

// The pages need not have their paragraphs level. Use the printed line or the
// translation area's own offset, including on the far side of a column break.
function matchAt(event: MouseEvent, text: PageText, paragraphs: Paragraphs): Match | undefined {
  if (!(event.target instanceof Element)) {
    return undefined;
  }
  const page = event.target.closest<HTMLElement>(".page[data-page]");
  if (!page) {
    return undefined;
  }
  const { clientX: x, clientY: y } = event;
  if (page.hasAttribute("data-translated")) {
    const area = event.target.closest<HTMLElement>(AREA);
    const number = Number(area?.dataset.blockTranslated);
    const paragraph = paragraphs.get(number);
    if (!area || !paragraph) {
      return undefined;
    }
    const words = area.querySelector<HTMLElement>(".area-text");
    const start = paragraph.starts.get(area.dataset.piece ?? "");
    const at = words && characterUnder(words, x, y);
    const offset = start === undefined || at == null ? undefined : start + at;
    return { number, sentence: sentenceAt(paragraph, "translation", offset) };
  }
  const rect = page.getBoundingClientRect();
  const point = { x: (x - rect.left) / rect.width, y: (y - rect.top) / rect.height };
  const index = Number(page.dataset.page);
  const found = nearestLine(text.onPages.get(index) ?? [], point, rect.height / rect.width);
  if (!found || found.depths > 0.5) {
    return undefined;
  }
  const { line } = found;
  const number = line.blockNumber;
  const paragraph = paragraphs.get(number);
  if (!paragraph) {
    return undefined;
  }
  text.read(index);
  const at = line.whole ? undefined : text.spanAt(line, point).start;
  return { number, sentence: sentenceAt(paragraph, "source", at) };
}

function lineBox(box: Box, index: number) {
  return (
    <div
      key={index}
      aria-hidden
      style={{
        left: percent(box.left),
        top: percent(box.top),
        width: percent(box.width),
        height: percent(box.height),
      }}
    />
  );
}

export function ComparedLines({ text, page }: { text: PageText; page: number }) {
  const { match, paragraph } = useContext(Comparing);
  if (!match || !paragraph) {
    return null;
  }
  const { number, sentence } = match;
  const lines = text.ofBlocks.get(number)?.filter((line) => line.place.page === page);
  if (!lines?.length) {
    return null;
  }
  // Use one continuous wash per column, including the leading between lines.
  // Only the sentence itself follows the precise edges of the printed words.
  const rooms = paragraph.areas.filter((area) => area.page === page);
  const boxes = sentence && lines.flatMap((line) =>
    text.coveredBox(line, sentence.source.start, sentence.source.end) ?? [],
  );
  return (
    <>
      <div className="compared-lines">{rooms.map((area, i) => lineBox(area.box, i))}</div>
      {boxes?.length ? <div className="compared-sentence">{boxes.map(lineBox)}</div> : null}
    </>
  );
}

// A page rendered after navigation must also receive the selected sentence.
// Only the handful of drawn pages have areas, even in a long paper.
function showTranslation(viewer: HTMLElement, paragraph: Paragraph, match: Match) {
  const { sentence } = match;
  if (!sentence) {
    return;
  }
  const ranges = [...viewer.querySelectorAll<HTMLElement>(
    `.area[data-block-translated="${match.number}"]`,
  )].flatMap((area) => {
    const start = paragraph.starts.get(area.dataset.piece ?? "");
    const words = area.querySelector<HTMLElement>(".area-text");
    return start === undefined || !words ? [] : sentenceRange(words, sentence.translation, start);
  });
  return lightSentences("page-sentence", ranges);
}

type Choice = Match & { inPlace?: boolean };

// The first Next starts where the reader is. Look in reading order across both
// columns, including a paragraph continued from an earlier page. Keep the view
// still if the paragraph is already visible, even if its beginning is not.
function firstParagraph(
  viewer: HTMLElement,
  text: PageText,
  paragraphs: Paragraphs,
): Choice | undefined {
  const { top, foot } = uncovered(viewer);
  for (const [page, pair] of [...viewer.children].entries()) {
    const rect = pair.getBoundingClientRect();
    if (rect.bottom <= top) {
      continue;
    }
    let visible: number | undefined;
    let following: number | undefined;
    // Translation flows need not be mounted in the document's reading order.
    const consider = (number: number, start: number, end: number) => {
      if (end <= top || end <= start || !paragraphs.has(number)) {
        return;
      }
      if (start < foot) {
        visible = Math.min(visible ?? number, number);
      } else {
        following = Math.min(following ?? number, number);
      }
    };
    const areas = pair.hasAttribute("data-paired") ? [] : pair.querySelectorAll<HTMLElement>(AREA);
    if (areas.length) {
      // A short translation can be well above the lines it stands for.
      for (const area of areas) {
        const box = area.getBoundingClientRect();
        const cut = area.closest(".flow[data-cut]")?.getBoundingClientRect();
        const bottom = cut ? Math.min(box.bottom, cut.bottom) : box.bottom;
        consider(Number(area.dataset.blockTranslated), box.top, bottom);
      }
    } else {
      // Printed lines also locate the next paragraph on a page not yet drawn.
      for (const { blockNumber, place } of text.onPages.get(page) ?? []) {
        const start = rect.top + place.top * rect.height;
        consider(blockNumber, start, start + place.height * rect.height);
      }
    }
    if (visible !== undefined) {
      return { number: visible, inPlace: true };
    }
    if (following !== undefined) {
      return { number: following };
    }
  }
  return undefined;
}

// When the sheet opens make only the scroll needed to clear it. A paragraph
// reached with Previous or Next might be on a page not drawn yet.
function reveal(viewer: HTMLElement, text: PageText, match: Match) {
  const lines = text.ofBlocks.get(match.number);
  const first = lines?.find((line) => !match.sentence || line.end > match.sentence.source.start);
  if (!first) {
    return;
  }
  const place = first.place;
  const pair = viewer.children[place.page];
  if (!pair) {
    return;
  }
  const page = pair.getBoundingClientRect();
  const translated = pair.querySelector(`.area[data-block-translated="${match.number}"]`);
  const rect = translated?.getBoundingClientRect();
  const last = lines?.filter((line) =>
    line.place.page === place.page && (!match.sentence || line.start < match.sentence.source.end),
  ).at(-1) ?? first;
  const start = rect?.top ?? page.top + place.top * page.height;
  const end = rect?.bottom ?? page.top + (last.place.top + last.place.height) * page.height;
  const { top, foot } = uncovered(viewer);
  const room = foot - top;
  if (start < top || end > foot) {
    const space = Math.max(0, room - (end - start));
    (scrollerOf(viewer) ?? document.scrollingElement)?.scrollBy({
      top: start - top - space / 2,
    });
  }
}

export function PageComparison({
  viewer,
  text,
  paragraphs,
  paired,
  pointed,
  children,
}: {
  viewer: RefObject<HTMLDivElement | null>;
  text: PageText;
  paragraphs?: Paragraphs;
  paired: boolean;
  pointed: PagePlace[];
  children: ReactNode;
}) {
  const { publish, focused, original } = useComparisonLayout();
  const [hover, setHover] = useState<Match>();
  const [chosen, choose] = useState<Choice>();
  const [request, ask] = useState<object>();
  const active = paragraphs !== undefined;
  const order = useMemo(() => [...(paragraphs?.keys() ?? [])], [paragraphs]);
  const paragraph = chosen && paragraphs?.get(chosen.number);
  const index = paragraph ? order.indexOf(paragraph.number) : -1;
  const check = useCallback((match: Match) => {
    choose(match);
    ask({});
  }, []);

  useLayoutEffect(() => {
    choose(undefined);
    ask(undefined);
    setHover(undefined);
  }, [active, pointed, text]);

  useLayoutEffect(() => {
    if (!active) {
      publish(undefined);
      return;
    }
    publish({
      paired,
      paragraph,
      index,
      count: order.length,
      sentence: chosen?.sentence,
      request,
      step(delta) {
        if (index < 0) {
          if (delta > 0 && viewer.current) {
            choose(firstParagraph(viewer.current, text, paragraphs));
          }
          return;
        }
        const number = order[index + delta];
        if (number !== undefined) {
          choose({ number });
        }
      },
      select(sentence) {
        if (paragraph) {
          choose({ number: paragraph.number, sentence });
        }
      },
    });
  }, [active, paired, paragraph, index, order, chosen, request, publish, viewer, text, paragraphs]);
  useLayoutEffect(() => () => publish(undefined), [publish]);

  useLayoutEffect(() => {
    if (!chosen || chosen.inPlace || !active) {
      return;
    }
    // After the tool has claimed its share of the phone's screen.
    const frame = requestAnimationFrame(() => {
      if (viewer.current) {
        reveal(viewer.current, text, chosen);
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [chosen, viewer, text, original, active]);

  // Pointer movement changes only transient ink. A press chooses a paragraph.
  // A hold, selection, drag, pinch or double press belongs to normal reading.
  useLayoutEffect(() => {
    setHover(undefined);
    const pages = viewer.current;
    if (!pages || !paragraphs) {
      return;
    }
    const own = new AbortController();
    const { signal } = own;
    let timer: number | undefined;
    let down: PointerEvent | undefined;
    const clear = () => setHover(undefined);
    const cancel = () => {
      window.clearTimeout(timer);
      down = undefined;
      clear();
    };
    const move = (event: PointerEvent) => {
      if (down && Math.hypot(event.clientX - down.clientX, event.clientY - down.clientY) > 8) {
        down = undefined;
      }
      if (!paired || event.pointerType === "touch" || event.buttons !== 0) {
        return;
      }
      const next = matchAt(event, text, paragraphs);
      setHover((before) =>
        before?.number === next?.number && before?.sentence === next?.sentence ? before : next,
      );
    };
    const press = (event: MouseEvent) => {
      const start = down;
      down = undefined;
      if (
        !start ||
        event.defaultPrevented ||
        event.detail > 1 ||
        event.timeStamp - start.timeStamp >= HOLD ||
        Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) > 8 ||
        !(event.target instanceof Element) ||
        event.target.closest("button, a, .page-link") ||
        event.target.closest('.flow[role="button"]')
      ) {
        return;
      }
      const next = matchAt(event, text, paragraphs);
      if (!next) {
        return;
      }
      timer = window.setTimeout(() => {
        if (!getSelection()?.isCollapsed) {
          return;
        }
        if (!paired) {
          check(next);
        } else if (focused) {
          choose(next);
        }
      }, start.pointerType === "touch" ? 0 : DOUBLE_PRESS);
    };
    pages.addEventListener("pointerdown", (event) => {
      cancel();
      if (event.isPrimary && event.button === 0) {
        down = event;
      }
    }, { signal });
    pages.addEventListener("pointermove", move, { signal });
    pages.addEventListener("pointerleave", clear, { signal });
    pages.addEventListener("pointercancel", cancel, { signal });
    pages.addEventListener("click", press, { signal });
    document.addEventListener("scroll", (event) => {
      const target = event.target;
      if (target === document || (target instanceof Element && target.contains(pages))) {
        cancel();
      }
    }, { capture: true, signal });
    window.addEventListener("blur", cancel, { signal });
    return () => {
      window.clearTimeout(timer);
      own.abort();
    };
  }, [paragraphs, viewer, text, paired, focused, check]);

  const match = active ? hover ?? (paired && !focused ? undefined : chosen) : undefined;
  const comparison = useMemo(
    () => ({
      match,
      paragraph: match && paragraphs?.get(match.number),
      check: active && !paired ? check : undefined,
    }),
    [match, active, paragraphs, paired, check],
  );
  useLayoutEffect(() => {
    const pages = viewer.current;
    if (!pages || !match?.sentence || (!paired && original)) {
      return;
    }
    const block = paragraphs?.get(match.number);
    if (!block) {
      return;
    }
    let remove = showTranslation(pages, block, match);
    const watcher = new MutationObserver(() => {
      remove?.();
      remove = showTranslation(pages, block, match);
    });
    watcher.observe(pages, { childList: true, subtree: true, characterData: true });
    return () => {
      watcher.disconnect();
      remove?.();
    };
  }, [viewer, match, paragraphs, original, paired]);

  return <Comparing value={comparison}>{children}</Comparing>;
}
