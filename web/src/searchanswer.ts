import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { requestReason, searchLibrary, type Findings, type Found, type Sought } from "./client";

// What the search's box asks of the service, and what it is answered: the words typed and the
// choice of the chips, shared by every box, and the answer to them, asked for as the reader pauses
// in typing.

// What the reader has typed and chosen, shared by every box, so that a search made in another box
// begins where the last one was left.
export type Typed = { query: string; sought: Sought };
let typed: Typed = { query: "", sought: "all" };
const listeners = new Set<() => void>();

function onTyped(notify: () => void): () => void {
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
  };
}

export function typeIn(change: Partial<Typed>): void {
  typed = { ...typed, ...change };
  listeners.forEach((notify) => notify());
}

export function useTyped(): Typed {
  return useSyncExternalStore(onTyped, () => typed);
}

// How long the reader pauses in typing, in milliseconds, before what is typed is searched for.
const PAUSE_MS = 150;
// How long a search made while the index is being built waits before it is made again.
const BUILDING_AGAIN_MS = 2000;

// The answer to the search: none yet, a failure, or a page of what was found, with more pages
// added as they are asked for, for the words and the choice it was asked with.
type Ready = { state: "ready"; query: string; sought: Sought; findings: Findings; found: Found[] };
export type Answer = { state: "none" } | { state: "failed"; reason: string } | Ready;

// How many items and notes hold the words, for each chip, and whether they are of other words than
// those typed, whose answer is awaited.
export type Counts = { counted: Record<Sought, number>; old: boolean };

export type SearchAnswer = {
  answer: Answer;
  // The answer, where it is to the words typed and the chip chosen.
  answered: Ready | undefined;
  // Whether the index was still being built when the answer was given.
  building: boolean;
  // The counts of the last answer, whichever chip it was asked with, while words are typed.
  counts: Counts | undefined;
  retry: () => void;
  showMore: () => void;
};

// The words typed are searched for once the reader pauses, and not while an input method still
// composes them, nor while the panel is closed; a search asked for again before it is answered is
// abandoned. While the index is being built, the search is made again now and then.
export function useSearchAnswer(
  open: boolean,
  composing: boolean,
  words: string,
  sought: Sought,
): SearchAnswer {
  const [asking, setAsking] = useState(0);
  const [answer, setAnswer] = useState<Answer>({ state: "none" });
  const adding = useRef<AbortController>(undefined);
  const answered =
    answer.state === "ready" && answer.query === words && answer.sought === sought
      ? answer
      : undefined;

  useEffect(() => {
    if (!open || composing || words === "") {
      return undefined;
    }
    const own = new AbortController();
    const timer = setTimeout(() => {
      searchLibrary(words, sought, 0, own.signal).then(
        (findings) => {
          if (!own.signal.aborted) {
            setAnswer({ state: "ready", query: words, sought, findings, found: findings.found });
          }
        },
        (error: unknown) => {
          if (!own.signal.aborted) {
            setAnswer({ state: "failed", reason: requestReason(error) });
          }
        },
      );
    }, PAUSE_MS);
    return () => {
      clearTimeout(timer);
      own.abort();
    };
  }, [open, composing, words, sought, asking]);

  const building = answered?.findings.building === true;
  useEffect(() => {
    if (!open || !building) {
      return undefined;
    }
    const timer = setTimeout(() => setAsking((count) => count + 1), BUILDING_AGAIN_MS);
    return () => clearTimeout(timer);
  }, [open, building, answer]);

  function showMore() {
    if (answer.state !== "ready" || adding.current !== undefined) {
      return;
    }
    const before = answer;
    const own = new AbortController();
    adding.current = own;
    searchLibrary(before.query, before.sought, before.found.length, own.signal)
      .then(
        (page) =>
          setAnswer((now) =>
            now === before
              ? { ...before, findings: page, found: [...before.found, ...page.found] }
              : now,
          ),
        (error: unknown) =>
          setAnswer((now) =>
            now === before ? { state: "failed", reason: requestReason(error) } : now,
          ),
      )
      .finally(() => {
        if (adding.current === own) {
          adding.current = undefined;
        }
      });
  }

  const counts =
    answer.state === "ready" && words !== ""
      ? {
          counted: {
            all: answer.findings.items + answer.findings.notes,
            items: answer.findings.items,
            notes: answer.findings.notes,
          },
          old: answer.query !== words,
        }
      : undefined;
  return {
    answer,
    answered,
    building,
    counts,
    retry: () => setAsking((count) => count + 1),
    showMore,
  };
}
