import { useEffect, useSyncExternalStore } from "react";
import { kept } from "./browserkeeping";
import { listNotes, pinNote, Refused, removeNote, type Note, type NoteEntry } from "./client";
import type { Loaded } from "./loading";
import { firstWords } from "./notemarkdown";
import {
  blankAndUnborn,
  currentId,
  failureText,
  flushWriters,
  forget,
  noteGone,
  onBorn,
  onKept,
  onSessions,
  sessionOf,
  startNote,
  textOf,
} from "./notekeeping";
import type { Say, Words } from "./words";

// The notes of the library as the notebook lists them, and which of them is open.

const LOADING: Loaded<never> = { state: "loading" };
const NOT_FOUND = 404;
// How many characters of a note's Markdown its entry gives, from its start: the maxLength of the
// entry's opening in the protocol (tests/test_notes.py holds the two alike).
const OPENING_CHARACTERS = 240;

// A change this tab makes to the list of notes.
type Change = (entries: NoteEntry[]) => NoteEntry[];

const listeners = new Set<() => void>();
let notes: Loaded<NoteEntry[]> = LOADING;
let listReadings = 0;
// The reading of the list that was answered last, or failed: a later one is on its way.
let listAnswered = 0;
// The changes this tab made to the list since the reading on its way began.
let madeSince: Change[] = [];
const KEPT_OPEN_NOTE = kept("openNote");
let opened: string | undefined;
let openings = 0;
let left: string | undefined;
let justMade: string | undefined;

function tell(): void {
  listeners.forEach((notify) => notify());
}

function onChange(notify: () => void): () => void {
  listeners.add(notify);
  const unsubscribe = onSessions(notify);
  return () => {
    listeners.delete(notify);
    unsubscribe();
  };
}

export const EMPTY_NOTE: Words = { zh: "空白笔记", en: "Empty note" };

// What a note is called where it is listed or named: its title, or its first words.
export function noteName(title: string, markdown: string, say: Say): string {
  return title.trim() || firstWords(markdown) || say(EMPTY_NOTE);
}

function latestFirst(one: NoteEntry, other: NoteEntry): number {
  return other.changed.localeCompare(one.changed);
}

// A change this tab made to the list, once the service took it: made on the list on show at once,
// and again on what the reading of the list on its way answers, which the service may have given
// before it took the change.
function change(made: Change): void {
  if (listAnswered < listReadings) {
    madeSince.push(made);
  }
  if (notes.state === "ready") {
    notes = { state: "ready", value: made(notes.value) };
    tell();
  }
}

// The note as a list shows it, after it was kept. Its pin is the one the list holds, where it
// holds the note: a pin made here meanwhile is later than one a text kept on its way says. A list
// read since that holds a later change of the note, made elsewhere, keeps it.
function listed(note: Note): void {
  change((entries) => {
    const held = entries.find((one) => one.id === note.id);
    if (held !== undefined && Date.parse(held.changed) > Date.parse(note.changed)) {
      return entries;
    }
    const entry: NoteEntry = {
      id: note.id,
      title: note.title,
      opening: [...note.markdown].slice(0, OPENING_CHARACTERS).join(""),
      made: note.made,
      changed: note.changed,
      pinned: held === undefined ? note.pinned : held.pinned,
      items: [...new Set(note.passages.map((passage) => passage.item))],
    };
    return [entry, ...entries.filter((other) => other.id !== note.id)].sort(latestFirst);
  });
}

onKept(listed);

// The note open in this tab is kept with the tab, so that it is open again after a reload. A
// note started here and left with nothing written in it is not kept anywhere.
function remember(): void {
  const session = opened === undefined ? undefined : sessionOf(opened);
  if (opened === undefined || (session?.state === "ready" && session.unborn)) {
    KEPT_OPEN_NOTE.forget();
  } else {
    KEPT_OPEN_NOTE.keep(opened);
  }
}

// Opens the note this tab kept open, as a library is drawn: only then is it known whom the page is
// for, and what the tab kept for another account forgotten (browserkeeping.ts).
export function openKeptNote(): void {
  opened = KEPT_OPEN_NOTE.read() ?? undefined;
}

// Opens a note, or the list when none is given. The note open already stays open in its editor,
// with its undo history, its cursor and its scroll; an editor is made only for another note.
export function openNote(given: string | undefined): void {
  flushWriters();
  const noteId = given === undefined ? undefined : currentId(given);
  if (noteId === opened) {
    return;
  }
  if (opened !== undefined && blankAndUnborn(opened)) {
    forget(opened);
  }
  left = opened ?? left;
  opened = noteId;
  openings += 1;
  remember();
  tell();
}

// A note started here goes by its own id once it is kept, and stays open as it was.
onBorn((unborn, noteId) => {
  opened = opened === unborn ? noteId : opened;
  left = left === unborn ? noteId : left;
  justMade = justMade === unborn ? noteId : justMade;
  remember();
  tell();
});

// How many times a note was opened: an editor is made for each opening, and not again when the
// open note comes to go by its own id.
export function useOpenings(): number {
  return useSyncExternalStore(onChange, () => openings);
}

export function openedNote(): string | undefined {
  return opened;
}

export function useOpenedNote(): string | undefined {
  return useSyncExternalStore(onChange, () => opened);
}

// The note the reader last went back to the list from, which the list brings into focus.
export function noteLeft(): string | undefined {
  return left;
}

// Whether the note was made just now by the reader, to be written in: asked once.
export function takeJustMade(noteId: string): boolean {
  const made = justMade === noteId;
  justMade = undefined;
  return made;
}

// Reads the list of notes. A reading begun now is answered with every change this tab made before
// it; the changes made while it is on its way are made again on its answer, so that none is undone
// by a list the service gave before it took them.
export function rereadNotes(): void {
  listReadings += 1;
  const reading = listReadings;
  madeSince = [];
  if (notes.state === "failed") {
    notes = LOADING;
    tell();
  }
  listNotes().then(
    (value) => {
      if (reading === listReadings) {
        listAnswered = reading;
        notes = {
          state: "ready",
          value: madeSince.reduce((entries, made) => made(entries), value),
        };
        madeSince = [];
        tell();
      }
    },
    (error: unknown) => {
      if (reading !== listReadings) {
        return;
      }
      listAnswered = reading;
      madeSince = [];
      // A list on show stays when it cannot be read again.
      if (notes.state !== "ready") {
        notes = { state: "failed", reason: failureText(error) };
        tell();
      }
    },
  );
}

// Reads the list of notes where the page has not read it yet, or where its last reading failed,
// as for what follows them without listing them, as 被 N 篇笔记引用 does. A list read, or one on
// its way, is not asked for again: a list that failed is loading once another reading begins.
export function readNotesOnce(): void {
  if (listReadings === 0 || notes.state === "failed") {
    rereadNotes();
  }
}

// The page coming back into view after it was hidden reads the list again, where it read it
// before, for what another tab or device changed meanwhile.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && listReadings > 0) {
    rereadNotes();
  }
});

// The notes of the library, read again whenever a list of them comes on show.
export function useNotes(): Loaded<NoteEntry[]> {
  useEffect(rereadNotes, []);
  return useSyncExternalStore(onChange, () => notes);
}

// The notes of the library as they were read last, for what follows them without listing them
// anew, as the reader's head and the notes space's sidebar do.
export function useNoteEntries(): Loaded<NoteEntry[]> {
  return useSyncExternalStore(onChange, () => notes);
}

// Pins a note, or unpins it, and the list says so at once, the note where it stands in it. The
// pin changes nothing else of the note, whose entry here may be later than the service's, as
// while its text is on its way. A note the list does not hold, as one made elsewhere since the
// list was read, comes into it as the service answers.
export async function pinNoteNow(noteId: string, pinned: boolean): Promise<void> {
  const entry = await pinNote(noteId, pinned);
  change((entries) =>
    entries.some((held) => held.id === entry.id)
      ? entries.map((held) => (held.id === entry.id ? { ...held, pinned: entry.pinned } : held))
      : [entry, ...entries].sort(latestFirst),
  );
}

function heldMarkdown(noteId: string): string | undefined {
  const session = sessionOf(noteId);
  return session?.state === "ready" ? textOf(session).markdown : undefined;
}

// What a note without a title is called in the list: its first words, from what is written in
// it this visit, or from how its entry says it begins.
export function useFirstWords(entry: NoteEntry): string {
  const held = useSyncExternalStore(onChange, () => heldMarkdown(entry.id));
  return firstWords(held ?? entry.opening);
}

// Starts a note to be written in, whose title takes the keyboard as its editor is made; it comes
// to be in the library when it first holds a title or text.
export function startWriting(): string {
  const noteId = startNote();
  justMade = noteId;
  return noteId;
}

// Opens a new note in the column beside the reader, to be written in.
export function makeNote(): void {
  openNote(startWriting());
}

// Removes a note. One that was removed elsewhere already is gone as asked. The place that has it
// open without removing it says that it is gone.
export async function dropNote(noteId: string): Promise<void> {
  try {
    await removeNote(noteId);
  } catch (error) {
    if (!(error instanceof Refused && error.status === NOT_FOUND)) {
      throw error;
    }
  }
  noteGone(noteId);
  change((entries) => entries.filter((entry) => entry.id !== noteId));
  if (opened === noteId) {
    opened = undefined;
    remember();
  }
  tell();
}
