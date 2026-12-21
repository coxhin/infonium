import { useEffect, useRef, useState } from "react";
import type { Motion } from "./comingin";
import {
  anchorsOf,
  readRevisions,
  readStanding,
  type Anchor,
  type Anchors,
  type Digest,
  type Standing,
  type Statement,
} from "./client";
import { itemLink, linkNow, revisionLink, useLink } from "./links";
import { reasonOf } from "./loading";
import { revisionTold } from "./revisionwords";
import type { Seat, Unshown } from "./seat";
import { FORMAT_LANGUAGES, useWords, type Say, type Words } from "./words";
import "./citing.css";

// How citations reach the source: showing a passage there, by its anchors, which fails at once
// when the source does not hold it, and taking the passage off show again.
export type Pointer = { show: (anchors: Anchors, view?: "pages") => void; hide: () => void };

// Said while the service is asked where a passage of another revision stands now.
const ASKING: Words = {
  zh: "这段文字出自这一篇的另一次读取，正在查找它在现在的版本里的位置…",
  en: "This passage is from another revision of this item. Looking for where it stands in the current revision…",
};
// Said, quietly, while a passage of another revision is shown where it stands now in words
// that differ a little from those it was cited or marked in.
const CHANGED_WORDS: Words = {
  zh: "这段文字出自这一篇的另一次读取，现在的版本里措辞略有不同，显示的是现在的样子。",
  en: "This passage is from another revision of this item. Its words differ a little in the current revision, which is shown.",
};
const UNNUMBERED: Words = { zh: "这一篇较早的一次读取", en: "an earlier revision of this item" };
// Said after UNNUMBERED where the item's revisions could not be read.
const NUMBER_UNREAD: Words<(reason: string) => string> = {
  zh: (reason) => `（读不到是第几次：${reason}）`,
  en: (reason) => ` (its number could not be read: ${reason})`,
};
const LOST_FROM: Words<(revision: string) => string> = {
  zh: (revision) => `这段文字出自${revision}的版本，现在这一篇里找不到了。`,
  en: (revision) => `This passage is from ${revision}, and is no longer in this item.`,
};
const UNPLACED: Words<(reason: string) => string> = {
  zh: (reason) => `查不到这段文字在现在的版本里的位置：${reason}`,
  en: (reason) => `Where this passage stands in the current revision could not be found: ${reason}`,
};
const OPEN_REVISION: Words<(revision: number) => string> = {
  zh: (revision) => `打开第 ${revision} 次读取的版本，看这段文字`,
  en: (revision) => `Open Revision ${revision} to see this passage`,
};
// A chip's title while its passage is looked for in the document the item holds now.
const LOOKING: Words<(title: string) => string> = {
  zh: (title) => `${title}\n（正在查找它现在的位置）`,
  en: (title) => `${title}\n(looking for where it stands now)`,
};
const ALL_LOST: Words<(count: number) => string> = {
  zh: (count) => `模型给出的 ${count} 处引文在原文里都找不到`,
  en: (count) =>
    count === 1
      ? "The citation the model gave cannot be found in the source"
      : `None of the ${count} citations the model gave can be found in the source`,
};
const SOURCE_NOT_FOUND: Words = { zh: "出处找不到", en: "Source not found" };
const NOTHING_TO_OPEN: Words = {
  zh: "这句话没有可以打开的出处",
  en: "This sentence has no source to open",
};
const NO_SOURCE: Words = { zh: "无出处", en: "No source" };
const MORE_LOST: Words<(count: number) => string> = {
  zh: (count) => `模型还给了 ${count} 处引文，在原文里找不到`,
  en: (count) =>
    count === 1
      ? "The model gave 1 more citation, which cannot be found in the source"
      : `The model gave ${count} more citations, which cannot be found in the source`,
};
const MORE_NOT_FOUND: Words<(count: number) => string> = {
  zh: (count) => `另 ${count} 处未找到`,
  en: (count) => `${count} more not found`,
};

// Why a passage is not shown, said in the language on show when it is drawn: the column's own
// words, with the service's reason in them where it gave one, or the reason a view of the
// reader gave, as it gave it.
export type Reason = (say: Say) => string;

// How the column offers to show a passage that the document the item holds now has lost: in
// the revision it is of, by its number.
export type Opening = { revision: number; open: () => void };

// Where a passage awaited stands in the document the item holds now, as the service said, and
// what is said quietly of it there.
type KnownPlace = { at: Anchors; said: Words | undefined };

// What the column last pointed at. A passage pointed at, asked about, or lost belongs to the
// life of the reader it was pointed at in. A passage that opens an item waits for that item's
// reader, opened by the link it names (or, where it names none, the link the window is at),
// and is shown through it once it is on show; where it is known already where the passage
// stands there, it is shown there. It is given up when the reader selects an item that is
// neither the one it was pressed in nor the one it opens.
type Pointing =
  | { state: "nowhere" }
  | {
      state: "shown";
      anchors: Anchors;
      said: Words | undefined;
      item: string | undefined;
      life: number | undefined;
    }
  | { state: "asking"; anchors: Anchors; item: string | undefined; life: number | undefined }
  | {
      state: "lost";
      reason: Reason;
      opening: Opening | undefined;
      item: string | undefined;
      life: number | undefined;
    }
  | {
      state: "awaiting";
      anchors: Anchors;
      standing: KnownPlace | undefined;
      itemId: string;
      link: string | undefined;
      from: string | undefined;
    };

const NOWHERE: Pointing = { state: "nowhere" };

// The one way the column points at passages, shared by the digest, the chat and the notebook,
// so that one passage at most is pressed and one reason at most is said. A passage is given by
// its anchors: a citation's one, or one for each block a marked passage runs through. A
// passage of the document on show is shown in it; a passage of another revision of the item is
// shown where it stands in the document the item holds now, once the service has said where.
export type Citing = {
  point: (anchors: Anchors, view?: "pages") => void;
  // The passage is shown by opening its item at it; it is pressed once the item's reader is
  // on show and shows it.
  awaitOpening: (anchors: Anchors, itemId: string) => void;
  // The passage is shown in the revision of that number of its item, which is opened for it:
  // the passage is awaited and the link changed at once, so that no reader on show before it
  // is taken for the one opened.
  openInRevision: (anchors: Anchors, itemId: string, revision: number) => void;
  fail: (reason: Reason) => void;
  hide: () => void;
  // Whether the passage on show begins with this anchor: one of the same place in the same
  // document, since a panel drawn again while the reader returns to what the item holds now
  // holds the same citations in other objects.
  isPressed: (anchor: Anchor) => boolean;
  // Whether the passage being asked about begins with this anchor.
  isAsking: (anchor: Anchor) => boolean;
  lost: Reason | undefined;
  // Beside a lost passage, the way to show it in the revision it is of, where there is one.
  opening: Opening | undefined;
  // What is said quietly of the passage on show or asked about.
  said: Words | undefined;
};

// Where a passage of another revision stands in the document the item holds now, as the
// column tells it: found at these anchors, lost from a revision named so, or not known.
type Answer =
  | { kind: "found"; at: Anchors; exact: boolean }
  | { kind: "lost"; told: (say: Say) => string; revision: number | undefined }
  | { kind: "failed"; reason: string };

// The revision a lost passage is of, as a sentence names it, and its number where the
// service tells it.
async function lostFrom(itemId: string, anchors: Anchors): Promise<Answer> {
  try {
    const { revisions } = await readRevisions(itemId);
    const revision = revisions.find((held) => held.document === anchors[0].document_id);
    return revision === undefined
      ? { kind: "lost", told: (say) => say(UNNUMBERED), revision: undefined }
      : { kind: "lost", told: (say) => revisionTold(revision, say), revision: revision.number };
  } catch (error) {
    const reason = reasonOf(error);
    return {
      kind: "lost",
      told: (say) => `${say(UNNUMBERED)}${say(NUMBER_UNREAD)(reason)}`,
      revision: undefined,
    };
  }
}

async function answerOf(itemId: string, anchors: Anchors): Promise<Answer> {
  let standing: Standing;
  try {
    standing = await readStanding(itemId, { anchors });
  } catch (error) {
    return { kind: "failed", reason: reasonOf(error) };
  }
  return standing.kind === "found"
    ? { kind: "found", at: anchorsOf(standing.passage), exact: standing.exact }
    : lostFrom(itemId, anchors);
}

function samePassage(one: Anchors, other: Anchors): boolean {
  return (
    one.length === other.length &&
    one.every(
      (anchor, index) =>
        anchor.document_id === other[index]?.document_id &&
        anchor.block_number === other[index].block_number &&
        anchor.start === other[index].start &&
        anchor.end === other[index].end,
    )
  );
}

// What is on show of a pointing: nothing of one that belongs to an item or a reader gone.
function onShow(
  pointing: Pointing,
  selected: string | undefined,
  life: number | undefined,
): Pointing {
  switch (pointing.state) {
    case "nowhere":
    case "awaiting":
      return pointing;
    case "shown":
    case "asking":
    case "lost":
      return pointing.item === selected && pointing.life === life ? pointing : NOWHERE;
  }
}

function saidOf(pointing: Pointing): Words | undefined {
  switch (pointing.state) {
    case "shown":
      return pointing.said;
    case "asking":
      return ASKING;
    default:
      return undefined;
  }
}

export function useCiting(
  pointer: Pointer,
  selected: string | undefined,
  seat: Seat | undefined,
  unshown: Unshown | undefined,
): Citing {
  const [pointing, setPointing] = useState<Pointing>(NOWHERE);
  // The pointing as last set, for an answer that arrives later to see whether it is still the
  // one awaited.
  const latest = useRef<Pointing>(NOWHERE);
  const life = seat?.life;
  const link = useLink();

  function settle(next: Pointing) {
    latest.current = next;
    setPointing(next);
  }

  function show(anchors: Anchors, at: Anchors, said: Words | undefined, view?: "pages") {
    try {
      pointer.show(at, view);
      settle({ state: "shown", anchors, said, item: selected, life });
    } catch (error) {
      pointer.hide();
      const reason = reasonOf(error);
      settle({ state: "lost", reason: () => reason, opening: undefined, item: selected, life });
    }
  }

  function awaitOpening(anchors: Anchors, itemId: string) {
    settle({
      state: "awaiting",
      anchors,
      standing: undefined,
      itemId,
      link: undefined,
      from: selected,
    });
  }

  // Awaits the passage in the reader the link opens, and opens it.
  function openAt(
    anchors: Anchors,
    itemId: string,
    link: string,
    standing: KnownPlace | undefined,
  ) {
    settle({ state: "awaiting", anchors, standing, itemId, link, from: selected });
    location.hash = link;
  }

  function openInRevision(anchors: Anchors, itemId: string, revision: number) {
    openAt(anchors, itemId, revisionLink(itemId, revision), undefined);
  }

  // An earlier revision is on show: the reader returns to what the item holds now, and shows
  // the passage there once it is on show.
  function returnTo(on: Seat, anchors: Anchors, standing: KnownPlace) {
    openAt(anchors, on.itemId, itemLink(on.itemId), standing);
  }

  function openingOf(itemId: string, anchors: Anchors, revision: number): Opening {
    return { revision, open: () => openInRevision(anchors, itemId, revision) };
  }

  function ask(on: Seat, anchors: Anchors) {
    pointer.hide();
    const asking: Pointing = { state: "asking", anchors, item: selected, life };
    settle(asking);
    void answerOf(on.itemId, anchors).then((answer) => {
      if (latest.current !== asking) {
        return;
      }
      switch (answer.kind) {
        case "found": {
          const said = answer.exact ? undefined : CHANGED_WORDS;
          if (on.documentId === on.holding) {
            show(anchors, answer.at, said);
          } else {
            returnTo(on, anchors, { at: answer.at, said });
          }
          return;
        }
        case "lost": {
          const { told } = answer;
          settle({
            state: "lost",
            reason: (say) => say(LOST_FROM)(told(say)),
            opening:
              answer.revision === undefined
                ? undefined
                : openingOf(on.itemId, anchors, answer.revision),
            item: selected,
            life,
          });
          return;
        }
        case "failed": {
          const { reason } = answer;
          settle({
            state: "lost",
            reason: (say) => say(UNPLACED)(reason),
            opening: undefined,
            item: selected,
            life,
          });
          return;
        }
      }
    });
  }

  function point(anchors: Anchors, view?: "pages") {
    const documentId = anchors[0].document_id;
    if (seat === undefined || documentId === seat.documentId) {
      show(anchors, anchors, undefined, view);
    } else if (documentId === seat.holding) {
      returnTo(seat, anchors, { at: anchors, said: undefined });
    } else {
      // A second press while the answer is on its way waits for that answer.
      const before = latest.current;
      if (
        before.state !== "asking" ||
        before.life !== life ||
        !samePassage(before.anchors, anchors)
      ) {
        ask(seat, anchors);
      }
    }
  }

  // A passage that waits for its item is shown once the item's reader is on show as the link it
  // waits for opens it, or said to be lost when the item cannot be shown; it is dropped when
  // the reader turns to another item, or the window leaves the link it waits for before that
  // link's reader is on show. What was pointed at in a reader that has gone is dropped.
  useEffect(() => {
    if (pointing.state === "awaiting") {
      if (
        (selected !== pointing.itemId && selected !== pointing.from) ||
        (pointing.link !== undefined && linkNow() !== pointing.link)
      ) {
        settle(NOWHERE);
      } else if (seat?.itemId === pointing.itemId && seat.link === (pointing.link ?? linkNow())) {
        if (pointing.standing === undefined) {
          point(pointing.anchors);
        } else {
          show(pointing.anchors, pointing.standing.at, pointing.standing.said);
        }
      } else if (seat === undefined && unshown?.itemId === pointing.itemId) {
        const { reason } = unshown;
        settle({
          state: "lost",
          reason: () => reason,
          opening: undefined,
          item: selected,
          life: undefined,
        });
      }
    } else if (onShow(pointing, selected, life) !== pointing) {
      settle(NOWHERE);
    }
  }, [selected, life, pointing, unshown, link]);

  const current = onShow(pointing, selected, life);
  return {
    point,
    awaitOpening,
    openInRevision,
    fail(reason) {
      settle({ state: "lost", reason, opening: undefined, item: selected, life });
    },
    hide() {
      pointer.hide();
      settle(NOWHERE);
    },
    isPressed(anchor) {
      return current.state === "shown" && samePassage([current.anchors[0]], [anchor]);
    },
    isAsking(anchor) {
      return current.state === "asking" && samePassage([current.anchors[0]], [anchor]);
    },
    lost: current.state === "lost" ? current.reason : undefined,
    opening: current.state === "lost" ? current.opening : undefined,
    said: saidOf(current),
  };
}

// What the column says of the passage it points at: why it is not shown, with the way to show
// it in its own revision where there is one, or quietly how it is shown.
export function CitingNote({ citing }: { citing: Citing }) {
  const say = useWords();
  if (citing.lost !== undefined) {
    const { opening } = citing;
    return (
      <div className="lost status failed" role="alert">
        {citing.lost(say)}
        {opening !== undefined && (
          <button className="opening bare" onClick={opening.open}>
            {say(OPEN_REVISION)(opening.revision)}
          </button>
        )}
      </div>
    );
  }
  // The quiet line stays in the page while it says nothing, so that what it comes to say is
  // read out.
  return (
    <p className="lost status said" role="status">
      {citing.said !== undefined && say(citing.said)}
    </p>
  );
}

// What a statement's chips do not tell: that citations the model gave it were not found in
// their sources. A statement whose every citation was lost is a claim whose sources are not
// there, marked plainly. One that kept some says quietly how many more it was given. One that
// has none and lost none is marked only where every statement is meant to cite, as in a
// digest; an answer may rightly say what its sources do not cover. That mark does not say that
// the model gave no citation: a statement kept before the count of lost citations was kept
// reads as having lost none.
export function LostCitations({
  statement,
  citesAll,
}: {
  statement: Statement;
  citesAll: boolean;
}) {
  const say = useWords();
  const lost = statement.lost_citations;
  if (statement.anchors.length === 0 && lost > 0) {
    return (
      <span className="unsourced unfound" title={say(ALL_LOST)(lost)}>
        {say(SOURCE_NOT_FOUND)}
      </span>
    );
  }
  if (statement.anchors.length === 0 && citesAll) {
    return (
      <span className="unsourced" title={say(NOTHING_TO_OPEN)}>
        {say(NO_SOURCE)}
      </span>
    );
  }
  if (lost > 0) {
    return (
      <span className="also-lost" title={say(MORE_LOST)(lost)}>
        {say(MORE_NOT_FOUND)(lost)}
      </span>
    );
  }
  return null;
}

function passageKey(anchor: Anchor): string {
  return `${anchor.document_id}:${anchor.block_number}:${anchor.start}-${anchor.end}`;
}

// The number each passage a digest or an answer cites goes by: counted from 1 through the
// whole of it, in the order the passages are first cited, so that a passage cited again keeps
// its number and no two passages share one.
export type CitationNumbers = (anchor: Anchor) => number;

export function citationNumbers(statements: Statement[]): CitationNumbers {
  const numbers = new Map<string, number>();
  const numberOf = (anchor: Anchor) => {
    const key = passageKey(anchor);
    const known = numbers.get(key);
    if (known !== undefined) {
      return known;
    }
    const next = numbers.size + 1;
    numbers.set(key, next);
    return next;
  };
  statements.forEach((statement) => statement.anchors.forEach(numberOf));
  return numberOf;
}

// The motion under which the numbers of what was just written appear (citing.css): the
// keyframes of --appear.
export const NUMBERS_APPEARING: Motion = { className: "appearing", keyframes: "appear" };

const SPENT: Words<(model: string, input: string, output: string) => string> = {
  zh: (model, input, output) => `${model} · 输入 ${input} · 输出 ${output} tokens`,
  en: (model, input, output) => `${model} · in ${input} · out ${output} tokens`,
};

// What the model and its tokens cost, under a digest or an answer.
export function Spent({
  spent,
  effort,
}: {
  spent: Pick<Digest, "model" | "input_tokens" | "output_tokens">;
  effort?: string | null;
}) {
  const say = useWords();
  const format = say(FORMAT_LANGUAGES);
  return (
    <footer className="spent">
      {say(SPENT)(
        effort ? `${spent.model} · ${effort}` : spent.model,
        spent.input_tokens.toLocaleString(format),
        spent.output_tokens.toLocaleString(format),
      )}
    </footer>
  );
}

// A statement's citations as numbered chips, each titled with its quote. A chip whose passage
// is being looked for in the document the item holds now is drawn as waiting, never as on
// show.
export function Citations({
  anchors,
  numberOf,
  citing,
  titleOf,
  onPoint,
}: {
  anchors: Anchor[];
  numberOf: CitationNumbers;
  citing: Citing;
  titleOf: (anchor: Anchor) => string;
  onPoint: (anchor: Anchor) => void;
}) {
  const say = useWords();
  return anchors.map((anchor, anchorIndex) => {
    const asking = citing.isAsking(anchor);
    return (
      <button
        key={anchorIndex}
        className={asking ? "citation small asking" : "citation small"}
        title={asking ? say(LOOKING)(titleOf(anchor)) : titleOf(anchor)}
        aria-pressed={citing.isPressed(anchor)}
        aria-busy={asking}
        onClick={() => onPoint(anchor)}
      >
        {numberOf(anchor)}
      </button>
    );
  });
}
