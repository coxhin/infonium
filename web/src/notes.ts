import { useSyncExternalStore } from "react";
import { kept } from "./browserkeeping";
import { readEntry, writeNote, type Anchors } from "./client";
import { itemTitle } from "./entry";
import { appended, quoteMarkdown, statementMarkdown } from "./notemarkdown";
import {
  addLinked,
  currentId,
  adopt,
  failureText,
  freshen,
  handIn,
  letGo,
  newPassageId,
  NotSent,
  OVERTAKEN,
  REMOVED,
  sessionOf,
  textOf,
  whenKept,
  withdraw,
  writerOf,
  type Linked,
  type Ready,
  type Text,
} from "./notekeeping";
import { noteName, openedNote, openNote, useOpenedNote } from "./notelist";
import type { WordsPiece } from "./statementwords";
import { ENGLISH_LIST, wordsNow, type Words } from "./words";

// What is put into a note from elsewhere in the app, the ways to put it there, the one way to ask
// for a note to be shown, and how the notes space turns to the reading space at a note's passage.

// A passage that an excerpt rests on, and the item it lies in.
export type Cited = { anchors: Anchors; itemId: string };

// A statement infonium wrote, of a digest or an answer, with the passages it cites; or a
// passage quoted from a source, with what the reader noted on it, empty where nothing was.
export type Excerpt =
  | { kind: "statement"; words: WordsPiece[]; cited: Cited[] }
  | { kind: "quote"; cited: Cited; comment: string };

// Where an excerpt went: the note, and what it is called.
export type Noted = { noteId: string; title: string };

// The note the reader asked to see. Each asking is told from the one before it, so that
// asking for the same note again shows it again.
export type Shown = { noteId: string; asking: number };

// The title of a note made for an excerpt whose source has none, and what a source is called in
// an excerpt when it cannot be read; the excerpt is then refused or kept as the note's own
// request says. Both are written into the note in the language the interface is in then.
const UNTITLED_SOURCE: Words = { zh: "摘录", en: "Excerpts" };
const UNNAMED_SOURCE: Words = { zh: "原文", en: "Source" };
// Why an excerpt cannot be put at the cursor of a note.
const NOT_OPEN: Words = {
  zh: "这篇笔记没有在编辑器里打开",
  en: "This note is not open in an editor",
};
// Why an excerpt is not in a note, and the sources it was taken from.
const TAKEN_FROM: Words<(reason: string, titles: string[]) => string> = {
  zh: (reason, titles) => `${reason}（摘自${titles.map((title) => `《${title}》`).join("、")}）`,
  en: (reason, titles) =>
    `${reason} (from ${ENGLISH_LIST.format(titles.map((title) => `“${title}”`))})`,
};
// How many times an excerpt is put into a note that was written elsewhere meanwhile.
const ATTEMPTS = 3;

const listeners = new Set<() => void>();
let shown: Shown | undefined;
let turn: Turn | undefined;
// The note an excerpt was last put into in this tab, kept with the tab so that a reload keeps it.
const KEPT_LAST_NOTED = kept("lastNoted");
let lastNoted: string | undefined;
let excerpts: Promise<unknown> = Promise.resolve();
// Consecutive presses on the same target share the id of a note the first is still making.
let destination: { noteId: string | undefined } | undefined;

// Reads the note this tab last put an excerpt into, as a library is drawn: only then is it known
// whom the page is for, and what the tab kept for another account forgotten (browserkeeping.ts).
export function readKeptLastNoted(): void {
  lastNoted = KEPT_LAST_NOTED.read() ?? undefined;
}

function tell(): void {
  listeners.forEach((notify) => notify());
}

function noted(noteId: string): void {
  lastNoted = noteId;
  KEPT_LAST_NOTED.keep(noteId);
  tell();
}

// What the sources of an excerpt are called, by item, for those whose title could be read.
async function sourceTitles(cited: Cited[]): Promise<Map<string, string>> {
  const itemIds = [...new Set(cited.map((one) => one.itemId))];
  const titles = await Promise.all(
    itemIds.map((itemId) =>
      readEntry(itemId).then(
        (entry): [string, string][] => [[itemId, itemTitle(entry)]],
        (): [string, string][] => [],
      ),
    ),
  );
  return new Map(titles.flat());
}

function citedOf(excerpt: Excerpt): Cited[] {
  return excerpt.kind === "quote" ? [excerpt.cited] : excerpt.cited;
}

// An excerpt as Markdown, with the passages it links to under ids that the note does not use.
function written(
  excerpt: Excerpt,
  titles: ReadonlyMap<string, string>,
  taken: (passageId: string) => boolean,
): { markdown: string; linked: Map<string, Linked> } {
  const unnamed = wordsNow(UNNAMED_SOURCE);
  const linked = new Map<string, Linked>();
  for (const one of citedOf(excerpt)) {
    const passageId = newPassageId((candidate) => taken(candidate) || linked.has(candidate));
    linked.set(passageId, {
      passage: { anchors: one.anchors },
      itemId: one.itemId,
      title: titles.get(one.itemId) ?? unnamed,
      whereabouts: { kind: "found", anchors: one.anchors, exact: true },
    });
  }
  const [passageId = ""] = linked.keys();
  const markdown =
    excerpt.kind === "quote"
      ? quoteMarkdown(
          excerpt.cited.anchors.map((anchor) => anchor.quote),
          titles.get(excerpt.cited.itemId) ?? unnamed,
          passageId,
          excerpt.comment,
        )
      : statementMarkdown(excerpt.words, [...linked.keys()]);
  return { markdown, linked };
}

function draftPassages(linked: ReadonlyMap<string, Linked>): Text["passages"] {
  return [...linked].map(([id, { passage }]) => ({ id, passage }));
}

// Why an excerpt is not in a note, and the sources it was taken from where their titles were
// read; the control that asked says that it was not noted.
function notNoted(error: unknown, titles: ReadonlyMap<string, string>): Error {
  if (error instanceof NotSent) {
    return error;
  }
  const reason = failureText(error);
  const sources = [...new Set(titles.values())];
  return new Error(sources.length === 0 ? reason : wordsNow(TAKEN_FROM)(reason, sources));
}

async function intoNewNote(excerpt: Excerpt, titles: ReadonlyMap<string, string>): Promise<Noted> {
  const { markdown, linked } = written(excerpt, titles, () => false);
  const [first] = linked.values();
  const title = first?.title || wordsNow(UNTITLED_SOURCE);
  const note = await writeNote({ title, markdown, passages: draftPassages(linked), edition: 1 });
  adopt(note);
  return { noteId: note.id, title };
}

function readyNow(noteId: string): Ready | undefined {
  const session = sessionOf(noteId);
  return session?.state === "ready" ? session : undefined;
}

// Puts an excerpt at the end of a note: the note is read again unless this visit holds text of
// it not kept yet, and the note's text with the excerpt is sent. Only once the service has kept
// it does the excerpt stand in the open editor, so that an excerpt refused never stands in the
// note. A note written elsewhere meanwhile that is not open is read again and the excerpt put
// at its end once more. Undefined when the note is not there.
async function intoNote(
  noteId: string,
  excerpt: Excerpt,
  titles: ReadonlyMap<string, string>,
): Promise<Noted | undefined> {
  for (let attempt = 0; attempt < ATTEMPTS; attempt += 1) {
    const read = await freshen(noteId);
    if (read === undefined) {
      return undefined;
    }
    if (read.keeping.state === "overtaken") {
      throw new NotSent(wordsNow(OVERTAKEN));
    }
    if (read.keeping.state === "removed") {
      throw new NotSent(wordsNow(REMOVED));
    }
    // What is under way goes first, so that the excerpt's own request is sent at once and
    // what comes of it is its own.
    if (read.onItsWay.length > 0) {
      await whenKept(noteId, read.handedIn).catch(() => undefined);
    }
    const ready = readyNow(noteId);
    if (ready === undefined) {
      return undefined;
    }
    const editor = writerOf(noteId);
    const before = editor?.text() ?? textOf(ready);
    const { markdown, linked } = written(
      excerpt,
      titles,
      (passageId) =>
        ready.linked.has(passageId) || before.passages.some(({ id }) => id === passageId),
    );
    addLinked(noteId, linked);
    const number = handIn(
      noteId,
      {
        title: before.title,
        markdown: appended(before.markdown, markdown),
        passages: [...before.passages, ...draftPassages(linked)],
      },
      false,
      true,
    );
    try {
      await whenKept(noteId, number);
    } catch (error) {
      if (
        error instanceof NotSent &&
        editor === undefined &&
        readyNow(noteId)?.keeping.state === "overtaken"
      ) {
        await letGo(noteId);
        continue;
      }
      // The note holds again what it held before the excerpt, which the open editor shows, so
      // that whatever the reader does next sends only that.
      withdraw(noteId, before);
      throw error;
    }
    editor?.append(markdown);
    return {
      noteId: currentId(noteId),
      title: noteName(before.title, appended(before.markdown, markdown), wordsNow),
    };
  }
  throw new NotSent(wordsNow(OVERTAKEN));
}

// Choose at the press, before waiting for earlier turns, a comment or a source title. When
// the first excerpt makes a note, the rest of this answer goes into that same note.
function putIntoChosenNote(): PutDown {
  const noteId = openedNote() ?? lastNoted;
  if (destination === undefined || destination.noteId !== noteId) {
    destination = { noteId };
  }
  const target = destination;
  return async (excerpt) => {
    const titles = await sourceTitles(citedOf(excerpt));
    try {
      const into =
        (target.noteId === undefined ? undefined : await intoNote(target.noteId, excerpt, titles)) ??
        (await intoNewNote(excerpt, titles));
      target.noteId = into.noteId;
      noted(into.noteId);
      return into;
    } catch (error) {
      throw notNoted(error, titles);
    }
  };
}

// Puts an excerpt where the cursor is in a note open in an editor, as the notes space does: as a
// paste is put there, its passages linked under ids the note does not use, and kept with what is
// typed in the note.
export async function putAtCursor(noteId: string, excerpt: Excerpt): Promise<Noted> {
  const titles = await sourceTitles(citedOf(excerpt));
  const editor = writerOf(noteId);
  const ready = readyNow(noteId);
  if (editor === undefined || ready === undefined) {
    throw notNoted(new Error(wordsNow(NOT_OPEN)), titles);
  }
  const before = editor.text();
  const { markdown, linked } = written(
    excerpt,
    titles,
    (passageId) =>
      ready.linked.has(passageId) || before.passages.some(({ id }) => id === passageId),
  );
  addLinked(noteId, linked);
  editor.insert(markdown);
  noted(currentId(noteId));
  return {
    noteId: currentId(noteId),
    title: noteName(before.title, appended(before.markdown, markdown), wordsNow),
  };
}

// The note an excerpt goes into next from the column beside the reader: the note open in it, or
// the one an excerpt went into last in this tab; none where a new note is made for it.
export function useNotedNext(): string | undefined {
  const last = useSyncExternalStore(onShown, () => lastNoted);
  return useOpenedNote() ?? last;
}

// Puts an excerpt at the end of the note being written, with links to its passages, and makes
// a note for it when none is being written; the result says where it went, once it is kept.
export type PutDown = (excerpt: Excerpt) => Promise<Noted>;

// Takes a turn among the excerpts going into notes, at the moment it is asked for. The work runs
// once every turn asked for before it is over, however long that waits, and puts its excerpts
// down with what it is handed, so that nothing asked for later comes between them. A turn that
// fails ends, and the turns after it still run.
export function inTurn<Value>(
  work: (putExcerpt: PutDown) => Promise<Value>,
  put: PutDown = putIntoChosenNote(),
): Promise<Value> {
  const done = excerpts.then(() => work(put));
  excerpts = done.catch(() => undefined);
  return done;
}

// Puts one excerpt down in a turn of its own.
export function noteDown(excerpt: Excerpt): Promise<Noted> {
  return inTurn((putExcerpt) => putExcerpt(excerpt));
}

// Asks for a note to be shown: the notebook comes on show with the note open in it.
export function showNote(noteId: string): void {
  shown = { noteId, asking: (shown?.asking ?? 0) + 1 };
  openNote(noteId);
  tell();
}

// A turn from the notes space to the reading space at a passage of a note (jump ②): the item the
// window goes to, the passage that glows there, if any, and the note the column beside the reader
// opens in its 笔记 tab. The column takes it once the reading space is on show, which may be the
// first time it is drawn.
export type Turn = { noteId: string; itemId: string; anchors: Anchors | undefined };

// Turns to the reading space: the note is opened in the column's notebook, and the window goes to
// the link, a step of its own in the history.
export function turnToReading(taken: Turn, link: string): void {
  turn = taken;
  openNote(taken.noteId);
  tell();
  location.hash = link;
}

export function useTurn(): Turn | undefined {
  return useSyncExternalStore(onShown, () => turn);
}

// The column took the turn: it is not taken again.
export function tookTurn(taken: Turn): void {
  if (turn === taken) {
    turn = undefined;
    tell();
  }
}

function onShown(notify: () => void): () => void {
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
  };
}

export function useShownNote(): Shown | undefined {
  return useSyncExternalStore(onShown, () => shown);
}
