import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { percent } from "./areas";
import { MarkedText } from "./blocks";
import type { Block } from "./client";
import { nearestLine, type PageText } from "./pagelines";
import { measureAgainstFoot, uncovered } from "./scrolling";
import { SETTING_NAMES } from "./setting";
import { Sign } from "./signs";
import { useWords, type Words } from "./words";
import "./pagecomparison.css";

const CLOSE: Words = { zh: "关闭", en: "Close" };
const GAP = 8;
const AREA = ".area[data-block-translated]";

type Check = { number: number; anchor: HTMLElement; pointerY?: number };
type Comparison = {
  number?: number;
  check?: (paragraph: Check) => void;
};

export const Comparing = createContext<Comparison>({});

// The two pages need not have their paragraphs level. Use the block that owns the
// printed line, even when the translation runs into another column.
function paragraphAt(event: PointerEvent, text: PageText): number | undefined {
  if (event.pointerType === "touch" || event.buttons !== 0 || !(event.target instanceof Element)) {
    return undefined;
  }
  const page = event.target.closest<HTMLElement>(".page[data-page]");
  if (page === null) {
    return undefined;
  }
  if (page.hasAttribute("data-translated")) {
    const area = event.target.closest<HTMLElement>(AREA);
    return area === null ? undefined : Number(area.dataset.blockTranslated);
  }
  const rect = page.getBoundingClientRect();
  const found = nearestLine(
    text.onPages.get(Number(page.dataset.page)) ?? [],
    { x: (event.clientX - rect.left) / rect.width, y: (event.clientY - rect.top) / rect.height },
    rect.height / rect.width,
  );
  // Allow the gap between lines, but not a pointer in the margin or over a figure.
  if (found === undefined || found.depths > 0.5) {
    return undefined;
  }
  const number = found.line.blockNumber;
  return page.nextElementSibling?.querySelector(`.area[data-block-translated="${number}"]`)
    ? number
    : undefined;
}

export function ComparedLines({ text, page }: { text: PageText; page: number }) {
  const { number } = useContext(Comparing);
  if (number === undefined) {
    return null;
  }
  const lines = text.ofBlocks.get(number)?.filter((line) => line.place.page === page);
  return lines?.map(({ place }, i) => (
    <div
      key={i}
      className="compared-line"
      aria-hidden
      style={{
        left: percent(place.left),
        top: percent(place.top),
        width: percent(place.width),
        height: percent(place.height),
      }}
    />
  ));
}

// A single open paragraph for the whole viewer. Keeping the comparison here leaves
// the page drawings and their fitted translations alone as the pointer moves.
export function PageComparison({
  viewer,
  text,
  mode,
  children,
}: {
  viewer: RefObject<HTMLDivElement | null>;
  text: PageText;
  mode: "single" | "paired" | undefined;
  children: ReactNode;
}) {
  const [hover, setHover] = useState<number>();
  const [open, setOpen] = useState<Check>();
  useLayoutEffect(() => {
    setOpen(undefined);
    setHover(undefined);
    const pages = viewer.current;
    if (pages === null || mode !== "paired") {
      return;
    }
    const move = (event: PointerEvent) => setHover(paragraphAt(event, text));
    const clear = () => setHover(undefined);
    const own = new AbortController();
    const { signal } = own;
    pages.addEventListener("pointermove", move, { signal });
    pages.addEventListener("pointerleave", clear, { signal });
    pages.addEventListener("pointerdown", clear, { signal });
    document.addEventListener("scroll", clear, { capture: true, signal });
    window.addEventListener("blur", clear, { signal });
    return () => own.abort();
  }, [mode, viewer, text]);

  const close = useCallback(() => setOpen(undefined), []);
  const comparison = useMemo<Comparison>(() => {
    if (mode !== "single") {
      return { number: hover };
    }
    return {
      number: open?.number,
      check: (paragraph) =>
        setOpen((before) => (before?.anchor === paragraph.anchor ? undefined : paragraph)),
    };
  }, [mode, open, hover]);
  const block = open === undefined ? undefined : text.blocks[open.number];
  return (
    <Comparing value={comparison}>
      {children}
      {mode === "single" && open !== undefined && block !== undefined && (
        <SourceParagraph
          key={open.number}
          paragraph={open}
          block={block}
          onClose={close}
        />
      )}
    </Comparing>
  );
}

// Keep the translation where it is. The original paragraph can be longer than the
// space it left in the column, so it has its own scroll clear of the reader's tools.
function SourceParagraph({
  paragraph: { anchor, pointerY },
  block,
  onClose,
}: {
  paragraph: Check;
  block: Block;
  onClose: () => void;
}) {
  const say = useWords();
  const own = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const card = own.current;
    const pages = anchor.closest<HTMLElement>(".pages");
    if (card === null || pages === null) {
      onClose();
      return;
    }
    const place = () => {
      if (!anchor.isConnected || !anchor.checkVisibility()) {
        onClose();
        return;
      }
      const at = anchor.getBoundingClientRect();
      const bounds = pages.getBoundingClientRect();
      const { top, foot } = uncovered(pages);
      if (at.bottom <= top || at.top >= foot) {
        onClose();
        return;
      }
      const above = at.top - top;
      const below = foot - at.bottom;
      const beside = Math.max(at.left - bounds.left, bounds.right - at.right);
      const side = beside >= 320;
      const width = Math.min(460, (side ? beside : bounds.width) - 2 * GAP);
      // Only share the paragraph's own space if neither end has room for the heading
      // and a few lines. A long source scrolls inside the card.
      const minimum = Math.min(150, (foot - top) / 2);
      const room = side ? foot - top : Math.max(above, below, minimum);
      const after =
        !side && Math.max(above, below) < minimum && pointerY !== undefined
          ? pointerY < (foot + top) / 2
          : below >= above;
      card.style.width = `${width}px`;
      card.style.maxHeight = `${room - 2 * GAP}px`;
      const left = side
        ? at.left - bounds.left === beside
          ? at.left - width - GAP
          : at.right + GAP
        : at.left + (at.width - width) / 2;
      const y = side ? at.top : after ? at.bottom + GAP : at.top - card.offsetHeight - GAP;
      card.style.left = `${Math.max(bounds.left + GAP, Math.min(left, bounds.right - width - GAP))}px`;
      card.style.top = `${Math.max(top + GAP, Math.min(y, foot - card.offsetHeight - GAP))}px`;
    };
    place();
    if (anchor.matches(":focus-visible")) {
      card.focus({ preventScroll: true });
    }
    const size = new ResizeObserver(place);
    size.observe(anchor);
    size.observe(pages);
    const stop = measureAgainstFoot(place);
    return () => {
      stop();
      size.disconnect();
    };
  }, [anchor, pointerY, onClose]);

  function close() {
    anchor.focus({ preventScroll: true });
    onClose();
  }
  useEffect(() => {
    const ownEvents = new AbortController();
    const capture = { capture: true, signal: ownEvents.signal };
    const leave = (event: Event) => {
      const target = event.target;
      if (target instanceof Node && !own.current?.contains(target) && !anchor.contains(target)) {
        onClose();
      }
    };
    document.addEventListener("pointerdown", leave, capture);
    document.addEventListener("focusin", leave, capture);
    const scrolled = (event: Event) => {
      const target = event.target;
      if (target === document || (target instanceof Element && target.contains(anchor))) {
        onClose();
      }
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        close();
      }
    };
    document.addEventListener("scroll", scrolled, capture);
    document.addEventListener("keydown", escape, capture);
    return () => ownEvents.abort();
  }, [anchor, onClose]);
  return createPortal(
    <div
      className="source-paragraph"
      role="dialog"
      aria-label={say(SETTING_NAMES.source)}
      ref={own}
      tabIndex={-1}
    >
      <div className="source-heading">
        {say(SETTING_NAMES.source)}
        <button className="icon" aria-label={say(CLOSE)} onClick={close}>
          <Sign of="close" />
        </button>
      </div>
      <div dir="auto">
        <MarkedText text={block.text} marks={"marks" in block ? block.marks : []} />
      </div>
    </div>,
    document.body,
  );
}
