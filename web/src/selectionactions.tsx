import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type RefObject,
} from "react";
import type { Anchors } from "./client";
import { ADD_TO_NOTE } from "./commonwords";
import { markPassage, openHighlight, openMarkedAgain } from "./highlights";
import { reasonOf } from "./loading";
import type { Selected } from "./marking";
import { noteDown, showNote, type Noted } from "./notes";
import { uncovered } from "./scrolling";
import { useWords, type Words } from "./words";
import "./selectionactions.css";

// What is offered on a passage the reader has selected in a view of the reader: to mark it, to
// mark it and note something on it, or to put it into the note being written. A view hands
// the passage over through its marking, and keeps the selection until an action has used it.

// A press on an element of this class is a press on the actions, never one in the text.
export const SELECTION_ACTIONS_CLASS = "selection-actions";

// Space kept between the selection and the actions, in pixels. Where the pointer is a finger,
// the handles of the system's selection hang below the selection and its own menu stands above
// it, so the actions keep further down.
const GAP = 8;
const HANDLES_ROOM = 32;
const WINDOW_MARGIN = 8;
const FINGER = "(pointer: coarse)";

type Place = { left: number; top: number };

const NOTED_IN: Words<(title: string) => string> = {
  zh: (title) => `已记到笔记「${title}」`,
  en: (title) => `Added to the note “${title}”`,
};
const OPEN_NOTE: Words = { zh: "打开笔记", en: "Open note" };
const CLOSE: Words = { zh: "关闭", en: "Close" };
const NOT_MARKED: Words = { zh: "没有标上", en: "Not highlighted" };
const NOT_NOTED: Words = { zh: "没有记到笔记", en: "Not added to the note" };
// An action that failed, and why.
const BECAUSE: Words<(failure: string, reason: string) => string> = {
  zh: (failure, reason) => `${failure}：${reason}`,
  en: (failure, reason) => `${failure}: ${reason}`,
};
const ACTIONS: Words = { zh: "对选中的文字", en: "Selected words" };
const MARK: Words = { zh: "高亮", en: "Highlight" };
const MARK_TITLE: Words = { zh: "把选中的文字标为高亮", en: "Mark the selected words as a highlight" };
const COMMENT: Words = { zh: "批注", en: "Comment" };
const COMMENT_TITLE: Words = {
  zh: "标为高亮，并在笔记本里写批注",
  en: "Mark them as a highlight and write a comment in the notebook",
};
const NOTE_TITLE: Words = {
  zh: "把选中的文字摘进正在写的笔记",
  en: "Put the selected words into the note being written",
};

// Where the actions stand: below the selection's last line, else beside its end, else above
// it; always wholly inside the window, and clear of what covers the reader's foot, its status line
// or the column held at the foot of the window in one column. A last line that is itself under
// such a cover has the actions just above the cover.
function placeBy(at: DOMRect, width: number, height: number, foot: number): Place {
  const below = at.bottom + (matchMedia(FINGER).matches ? HANDLES_ROOM : GAP);
  const right = innerWidth - WINDOW_MARGIN - width;
  const bottom = foot - WINDOW_MARGIN - height;
  const within = (value: number, highest: number) =>
    Math.max(WINDOW_MARGIN, Math.min(value, highest));
  if (below <= bottom) {
    return { left: within(at.right - width / 2, right), top: below };
  }
  if (at.right + GAP <= right && at.top <= bottom) {
    return { left: at.right + GAP, top: within(at.top, bottom) };
  }
  return {
    left: within(at.right - width / 2, right),
    top: within(Math.min(at.top, foot) - GAP - height, bottom),
  };
}

// Keeps the element inside the reader's visible area by the rectangle it is to stand by, once
// its size is known, and again whenever what it says changes its size.
function usePlaced(at: DOMRect | undefined): {
  own: RefObject<HTMLDivElement | null>;
  style: CSSProperties;
} {
  const own = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<Place>();
  useLayoutEffect(() => {
    const element = own.current;
    if (at === undefined || element === null) {
      return;
    }
    const next = placeBy(at, element.offsetWidth, element.offsetHeight, uncovered(element).foot);
    if (next.left !== place?.left || next.top !== place.top) {
      setPlace(next);
    }
  });
  return {
    own,
    style:
      place === undefined
        ? { left: at?.right ?? 0, top: at?.bottom ?? 0, visibility: "hidden" }
        : { left: place.left, top: place.top },
  };
}

// Whether a press fell on a scroll bar: of the window, or of the element it was pressed in,
// beyond what that element shows of its content. Such a press scrolls, and is no press
// elsewhere in the page.
function onScrollBar(event: PointerEvent): boolean {
  const target = event.target;
  if (target === document.documentElement) {
    return (
      event.clientX >= document.documentElement.clientWidth ||
      event.clientY >= document.documentElement.clientHeight
    );
  }
  return (
    target instanceof HTMLElement &&
    (event.offsetX >= target.clientWidth || event.offsetY >= target.clientHeight)
  );
}

// Puts the element away on Escape and on a press outside it, and moves the focus into it
// on Tab from outside it, so that a reader who selected with keys reaches it next. A press on
// a scroll bar leaves it: the view hands the passage over again where it then stands. The Escape
// that puts it away is its own, and does not also collapse the sheet the column beside the reader
// is in one column (sheet.tsx).
function useAway(own: RefObject<HTMLDivElement | null>, on: boolean, away: () => void) {
  useEffect(() => {
    if (!on) {
      return;
    }
    const outside = (target: EventTarget | null) =>
      !(target instanceof Node && own.current?.contains(target) === true);
    const keyed = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        away();
      } else if (
        event.key === "Tab" &&
        !event.shiftKey &&
        !event.altKey &&
        !event.ctrlKey &&
        !event.metaKey &&
        outside(document.activeElement)
      ) {
        const first = own.current?.querySelector("button");
        if (first !== null && first !== undefined) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    const pressed = (event: PointerEvent) => {
      if (outside(event.target) && !onScrollBar(event)) {
        away();
      }
    };
    addEventListener("keydown", keyed, true);
    addEventListener("pointerdown", pressed, true);
    return () => {
      removeEventListener("keydown", keyed, true);
      removeEventListener("pointerdown", pressed, true);
    };
  }, [on, away]);
}

// Said once an excerpt has gone into a note: which note took it, with a way to see it there.
function NotedSaying({ noted, at, onAway }: { noted: Noted; at: DOMRect; onAway: () => void }) {
  const say = useWords();
  const { own, style } = usePlaced(at);
  useAway(own, true, onAway);
  return (
    <div
      ref={own}
      className={`${SELECTION_ACTIONS_CLASS} noted`}
      role="status"
      style={style}
    >
      <span>{say(NOTED_IN)(noted.title)}</span>
      <button
        onClick={() => {
          showNote(noted.noteId);
          onAway();
        }}
      >
        {say(OPEN_NOTE)}
      </button>
      <button className="quiet" aria-label={say(CLOSE)} onClick={onAway}>
        ×
      </button>
    </div>
  );
}

export function SelectionActions({
  itemId,
  selected,
}: {
  itemId: string;
  selected: Selected | undefined;
}) {
  const say = useWords();
  // What is said and done is of one passage: a view hands the same passage over again, with
  // where it stands now, after a scroll.
  const [problem, setProblem] = useState<{ of: Anchors; failed: Words; reason: string }>();
  const [awayFrom, setAwayFrom] = useState<Anchors>();
  const [working, setWorking] = useState(false);
  const [noted, setNoted] = useState<{ noted: Noted; at: DOMRect }>();
  const anchors = selected?.anchors;
  const shown = selected !== undefined && awayFrom !== anchors;
  const { own, style } = usePlaced(shown ? selected.at : undefined);
  const away = useCallback(() => setAwayFrom(anchors), [anchors]);
  useAway(own, shown, away);
  useEffect(() => {
    if (selected !== undefined) {
      setNoted(undefined);
    }
  }, [anchors]);

  if (!shown) {
    return noted === undefined ? null : (
      <NotedSaying noted={noted.noted} at={noted.at} onAway={() => setNoted(undefined)} />
    );
  }
  const { anchors: chosen, at, clear } = selected;

  // Each action uses the selection and lets it go only once it has done what it does; one
  // that fails says why and leaves the selection as it is.
  async function act(doing: () => Promise<void>, failed: Words) {
    if (working) {
      return;
    }
    setWorking(true);
    setProblem(undefined);
    try {
      await doing();
      clear();
    } catch (error) {
      setProblem({ of: chosen, failed, reason: reasonOf(error) });
    } finally {
      setWorking(false);
    }
  }

  const passage = { anchors: chosen };
  // A passage marked already opens the highlight it is, which the notebook says.
  const mark = () =>
    act(async () => {
      const { highlight, already } = await markPassage(itemId, passage, "");
      if (already) {
        openMarkedAgain({ itemId, highlightId: highlight.id, commenting: false });
      }
    }, NOT_MARKED);
  const comment = () =>
    act(async () => {
      const { highlight, already } = await markPassage(itemId, passage, "");
      const opened = { itemId, highlightId: highlight.id, commenting: true };
      (already ? openMarkedAgain : openHighlight)(opened);
    }, NOT_MARKED);
  const note = () =>
    act(async () => {
      const done = await noteDown({
        kind: "quote",
        cited: { anchors: chosen, itemId },
        comment: "",
      });
      setNoted({ noted: done, at });
    }, NOT_NOTED);

  return (
    <div
      ref={own}
      className={SELECTION_ACTIONS_CLASS}
      role="toolbar"
      aria-label={say(ACTIONS)}
      aria-busy={working}
      style={style}
      // A press on the actions is not a press in the text, which would let the selection go.
      onMouseDown={(event) => event.preventDefault()}
    >
      <button onClick={() => void mark()} title={say(MARK_TITLE)}>
        {say(MARK)}
      </button>
      <button onClick={() => void comment()} title={say(COMMENT_TITLE)}>
        {say(COMMENT)}
      </button>
      <button onClick={() => void note()} title={say(NOTE_TITLE)}>
        {say(ADD_TO_NOTE)}
      </button>
      {problem !== undefined && problem.of === chosen && (
        <span className="status failed" role="alert">
          {say(BECAUSE)(say(problem.failed), problem.reason)}
        </span>
      )}
    </div>
  );
}
