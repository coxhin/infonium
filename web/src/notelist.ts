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
// How many characters of a note's Markdown its entry gives, from its start (OPENING_CHARACTERS
// in api.py).
const OPENING_CHARACTERS = 240;

const listeners = new Set<() => void>();
let notes: Loaded<NoteEntry[]> = LOADING;
let listReadings = 0;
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

// The note as a list shows it, after it was kept. Its pin is the one the list holds, where it
// holds the note: a pin made here meanwhile is later than one a text kept on its way says.
function listed(note: Note): void {
  if (notes.state !== "ready") {
    return;
  }
  const held = notes.value.find((one) => one.id === note.id);
  const entry: NoteEntry = {
    id: note.id,
    title: note.title,
    opening: [...note.markdown].slice(0, OPENING_CHARACTERS).join(""),
    made: note.made,
    changed: note.changed,
    pinned: held === undefined ? note.pinned : held.pinned,
    items: [...new Set(note.passages.map((passage) => passage.item))],
  };
  const others = notes.value.filter((held) => held.id !== note.id);
  notes = {
    state: "ready",
    value: [entry, ...others].sort((one, other) => other.changed.localeCompare(one.changed)),
  };
  tell();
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

export function rereadNotes(): void {
  listReadings += 1;
  const reading = listReadings;
  if (notes.state === "failed") {
    notes = LOADING;
    tell();
  }
  listNotes().then(
    (value) => {
      if (reading === listReadings) {
        notes = { state: "ready", value };
        tell();
      }
    },
    (error: unknown) => {
      // A list on show stays when it cannot be read again.
      if (reading === listReadings && notes.state !== "ready") {
        notes = { state: "failed", reason: failureText(error) };
        tell();
      }
    },
  );
}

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
  if (notes.state === "ready") {
    notes = {
      state: "ready",
      value: notes.value.some((held) => held.id === entry.id)
        ? notes.value.map((held) =>
            held.id === entry.id ? { ...held, pinned: entry.pinned } : held,
          )
        : [entry, ...notes.value].sort((one, other) => other.changed.localeCompare(one.changed)),
    };
    tell();
  }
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
  if (notes.state === "ready") {
    notes = { state: "ready", value: notes.value.filter((entry) => entry.id !== noteId) };
  }
  if (opened === noteId) {
    opened = undefined;
    remember();
  }
  tell();
}
