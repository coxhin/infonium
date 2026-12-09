import { useRef, useState } from "react";
import type { Anchor, Statement } from "./client";
import { ADD_TO_NOTE } from "./commonwords";
import { announce } from "./announce";
import { reasonOf } from "./loading";
import { inTurn, showNote, type Cited, type Excerpt, type Noted, type PutDown } from "./notes";
import type { WordsPiece } from "./statementwords";
import { useWords, wordsNow, type Say, type Words } from "./words";
import "./notedown.css";

// One excerpt a press puts into a note, as it stands when the press comes: a highlight's
// comment may still be being typed then, and is kept first. It rejects, saying why, when the
// excerpt cannot be had.
export type PressedExcerpt = () => Promise<Excerpt>;

// What is put into a note at one press, in order, and how many citations were left out of it
// because the item they lie in could not be told. The control is drawn and pressed from it.
export type Taking = { excerpts: PressedExcerpt[]; leftOut: number };

// A failure the reader was told of where it happened, as a comment's field tells of a keeping
// it began: the control then shows only that nothing was noted, and announces nothing.
export class ToldElsewhere extends Error {}

// A failure says how many of the excerpts, counted from the first, the note took before it,
// and which note that was, so that a press after it puts in only the rest; and why, unless the
// reader was told why elsewhere.
type Noting =
  | { state: "idle" }
  | { state: "writing" }
  | { state: "noted"; noted: Noted; leftOut: number }
  | { state: "failed"; reason: string | undefined; taken: number; noted: Noted | undefined };

// A statement infonium wrote, with its words as they are shown, and one cited passage for each
// of its citations whose item can be told.
export function statementTaking(
  statements: Statement[],
  itemOf: (anchor: Anchor) => string | undefined,
  wordsOf: (text: string) => WordsPiece[],
): Taking {
  let leftOut = 0;
  const excerpts = statements.map((statement): PressedExcerpt => {
    const cited = statement.anchors.flatMap((anchor): Cited[] => {
      const itemId = itemOf(anchor);
      if (itemId === undefined) {
        leftOut += 1;
        return [];
      }
      return [{ anchors: [anchor], itemId }];
    });
    const excerpt: Excerpt = { kind: "statement", words: wordsOf(statement.text), cited };
    return () => Promise.resolve(excerpt);
  });
  return { excerpts, leftOut };
}

const LEFT_OUT_TITLE: Words<(leftOut: number) => string> = {
  zh: (leftOut) => `${leftOut} 处引文说不出出自哪一篇，记的时候不带上`,
  en: (leftOut) =>
    leftOut === 1
      ? "1 citation from an unknown item will be left out"
      : `${leftOut} citations from unknown items will be left out`,
};
const LEFT_OUT_NOTE: Words<(leftOut: number) => string> = {
  zh: (leftOut) => (leftOut === 0 ? "" : `；${leftOut} 处引文说不出出自哪一篇，没有带上`),
  en: (leftOut) =>
    leftOut === 0
      ? ""
      : leftOut === 1
        ? "; 1 citation from an unknown item was left out"
        : `; ${leftOut} citations from unknown items were left out`,
};
const NOTHING_TO_NOTE: Words = { zh: "没有可以记下的内容", en: "There is nothing to add" };
// What a failure says: of an excerpt in several, how many the note took, and that the rest were
// not taken; and why, unless the reader was told why elsewhere.
const FAILURE: Words<
  (reason: string | undefined, noted: Noted | undefined, taken: number, rest: number) => string
> = {
  zh: (reason, noted, taken, rest) => {
    const why = reason === undefined ? "" : `：${reason}`;
    if (taken === 0 || noted === undefined) {
      return `没有记下${why}`;
    }
    return `《${noted.title}》记下了前 ${taken} 句，其余 ${rest} 句没有记下${why}`;
  },
  en: (reason, noted, taken, rest) => {
    const why = reason === undefined ? "" : `: ${reason}`;
    if (taken === 0 || noted === undefined) {
      return `Not added${why}`;
    }
    const first = taken === 1 ? "the first sentence" : `the first ${taken} sentences`;
    const others = rest === 1 ? "the last one was" : `the other ${rest} were`;
    return `“${noted.title}” took ${first}; ${others} not added${why}`;
  },
};
const WRITING: Words = { zh: "正在记…", en: "Adding…" };
const NOTE_THE_REST: Words<(rest: number) => string> = {
  zh: (rest) => `记下其余 ${rest} 句`,
  en: (rest) => (rest === 1 ? "Add the last sentence" : `Add the other ${rest} sentences`),
};
const NAMED_LEAVING_OUT: Words<(named: string, leftOut: string) => string> = {
  zh: (named, leftOut) => `${named}（${leftOut}）`,
  en: (named, leftOut) => `${named} (${leftOut})`,
};
const NOTED_ANNOUNCED: Words<(title: string, leftOut: string) => string> = {
  zh: (title, leftOut) => `已记到笔记《${title}》${leftOut}`,
  en: (title, leftOut) => `Added to the note “${title}”${leftOut}`,
};
const NOTED_SAID: Words<(title: string, leftOut: string) => string> = {
  zh: (title, leftOut) => `已记到《${title}》${leftOut}`,
  en: (title, leftOut) => `Added to “${title}”${leftOut}`,
};
const VIEW: Words = { zh: "查看", en: "View" };

// Why the note took no more of the excerpts, unless the reader was told why elsewhere, and
// how far it had come.
class StoppedPartWay extends Error {
  constructor(
    readonly reason: string | undefined,
    readonly taken: number,
    readonly noted: Noted | undefined,
  ) {
    super(reason);
  }
}

// The excerpts from the given one on, begun at the press, go into the note one after another,
// each awaited, so that they arrive in the note in their order; the note that took the last is
// the one said.
async function noteFrom(
  pending: Promise<Excerpt>[],
  taken: number,
  noted: Noted | undefined,
  putExcerpt: PutDown,
): Promise<Noted> {
  let last = noted;
  for (const [index, excerpt] of pending.entries()) {
    try {
      last = await putExcerpt(await excerpt);
    } catch (error) {
      const reason = error instanceof ToldElsewhere ? undefined : reasonOf(error);
      throw new StoppedPartWay(reason, taken + index, last);
    }
  }
  if (last === undefined) {
    throw new StoppedPartWay(wordsNow(NOTHING_TO_NOTE), 0, undefined);
  }
  return last;
}

function failureNote(
  noting: Extract<Noting, { state: "failed" }>,
  count: number,
  say: Say,
): string {
  return say(FAILURE)(noting.reason, noting.noted, noting.taken, count - noting.taken);
}

function pressText(noting: Noting, rest: number, say: Say): string {
  if (noting.state === "writing") {
    return say(WRITING);
  }
  return noting.state === "failed" && noting.taken > 0 ? say(NOTE_THE_REST)(rest) : say(ADD_TO_NOTE);
}

// How the control is drawn: as its words, on a line or in a foot of its own, or as a mark in the
// gutter beside a statement, which always keeps its room, so that showing it moves no line.
export type NoteDownShape = "words" | "mark";

// The kind of button the control is (shared.css): a small box, which holds its words or its
// mark; or, among other actions said in words, as at the foot of a highlight, its words alone.
export type NoteDownKind = "icon" | "bare";

// The class of a statement that keeps a gutter for its control's mark.
export const NOTE_GUTTER = "note-gutter";

// The mark that stands for the control beside a statement; the control's name is its label.
const MARK = "✎";
const MARK_WRITING = "…";

// What the pointer is told of the control: a mark is named in words, and either says how many
// citations it leaves out.
function pressTitle(shape: NoteDownShape, leftOut: number, say: Say): string | undefined {
  const named = shape === "mark" ? say(ADD_TO_NOTE) : undefined;
  if (leftOut === 0) {
    return named;
  }
  const leaving = say(LEFT_OUT_TITLE)(leftOut);
  return named === undefined ? leaving : say(NAMED_LEAVING_OUT)(named, leaving);
}

// The control that puts what infonium wrote, or a highlight, into the note being written.
// It is quiet until the pointer is over what it belongs to or the keyboard is in it, and
// keeps its room meanwhile; once it has something to say, it stays on show.
//
// A press by the pointer takes the keyboard only once it is a press, not as the button goes
// down: a comment field open elsewhere is then left, and keeps its comment by itself, only after
// the press, so that the field closing cannot move the control from under the pointer before the
// press ends. A press by the keyboard finds it here already. While it writes, the control
// takes no press but keeps the keyboard, as a disabled button would not, so that Enter presses
// it again once it is done or has failed. A control given its own way to put excerpts down, as the
// notes space puts them at the cursor of the note on show, offers no way to view the note.
export function NoteDown({
  taking,
  label,
  shape = "words",
  kind = "icon",
  put,
}: {
  taking: Taking;
  label: string;
  shape?: NoteDownShape;
  kind?: NoteDownKind;
  put?: PutDown;
}) {
  const say = useWords();
  const [noting, setNoting] = useState<Noting>({ state: "idle" });
  const pressButton = useRef<HTMLButtonElement>(null);

  const { excerpts, leftOut } = taking;
  // After a failure part way, a press puts in only what the note has not taken.
  const taken = noting.state === "failed" ? noting.taken : 0;
  const rest = excerpts.length - taken;

  async function press() {
    if (noting.state === "writing") {
      pressButton.current?.focus({ preventScroll: true });
      return;
    }
    // The excerpts are begun before the press takes the keyboard, so that a comment still being
    // typed is kept by the press, which tells how that went, and not by the field it leaves.
    const pending = excerpts.slice(taken).map((excerpt) => excerpt());
    // One that is not reached, as after a failure before it, is not awaited.
    pending.forEach((excerpt) => void excerpt.catch(() => undefined));
    pressButton.current?.focus({ preventScroll: true });
    setNoting({ state: "writing" });
    const before = noting.state === "failed" ? noting.noted : undefined;
    try {
      const noted = await inTurn(
        (putExcerpt) => noteFrom(pending, taken, before, putExcerpt),
        put,
      );
      setNoting({ state: "noted", noted, leftOut });
      announce(wordsNow(NOTED_ANNOUNCED)(noted.title, wordsNow(LEFT_OUT_NOTE)(leftOut)));
    } catch (error) {
      const failed =
        error instanceof StoppedPartWay
          ? { reason: error.reason, taken: error.taken, noted: error.noted }
          : { reason: reasonOf(error), taken, noted: undefined };
      const next = { state: "failed" as const, ...failed };
      setNoting(next);
      if (next.reason !== undefined) {
        announce(failureNote(next, excerpts.length, wordsNow));
      }
    }
  }

  return (
    <span className="notedown" data-state={noting.state} data-shape={shape}>
      <button
        ref={pressButton}
        className={kind === "icon" ? "notedown-press icon small" : "notedown-press bare"}
        aria-label={taken === 0 ? label : undefined}
        title={pressTitle(shape, leftOut, say)}
        aria-disabled={noting.state === "writing"}
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => void press()}
      >
        {shape === "mark" ? (
          <span aria-hidden="true">{noting.state === "writing" ? MARK_WRITING : MARK}</span>
        ) : (
          pressText(noting, rest, say)
        )}
      </button>
      {noting.state === "noted" && (
        <span className="notedown-said">
          {say(NOTED_SAID)(noting.noted.title, say(LEFT_OUT_NOTE)(noting.leftOut))}
          {put === undefined && (
            <button className="notedown-show bare" onClick={() => showNote(noting.noted.noteId)}>
              {say(VIEW)}
            </button>
          )}
        </span>
      )}
      {noting.state === "failed" && (
        <span className="notedown-said failed">{failureNote(noting, excerpts.length, say)}</span>
      )}
    </span>
  );
}
