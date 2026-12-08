import type { ItemEntry, NoteEntry } from "./client";
import type { NotesScope } from "./links";

// Which notes each scope of the notes space holds, how many, and in what order its list shows
// them. A note is in a folder's scope where it cites an item in that folder, in 未分类 where it
// cites an item in no folder, and so in as many as the folders of the items it cites; an item the
// library does not list, as one removed, is in no folder.

// A note is recent while it was changed in the last this many days.
export const RECENT_DAYS = 7;
const DAY_MS = 24 * 60 * 60 * 1000;

// The folder each item of the library is in, null for one in none.
export type FolderOf = ReadonlyMap<string, string | null>;

export function folderOfItems(entries: ItemEntry[]): FolderOf {
  return new Map(entries.map((entry) => [entry.id, entry.folder]));
}

// What the sidebar tells of each scope: how many notes it holds.
export type Counts = {
  all: number;
  pinned: number;
  recent: number;
  unfiled: number;
  uncited: number;
  folders: ReadonlyMap<string, number>;
};

function isRecent(note: NoteEntry, now: Date): boolean {
  return now.getTime() - Date.parse(note.changed) <= RECENT_DAYS * DAY_MS;
}

function foldersCited(note: NoteEntry, folderOf: FolderOf): Set<string | null> {
  return new Set(note.items.map((itemId) => folderOf.get(itemId) ?? null));
}

// Whether a scope holds a note. The scopes of folders, and 未分类, are told only once the items
// are read: until then they hold nothing.
export function holds(
  scope: NotesScope,
  note: NoteEntry,
  folderOf: FolderOf | undefined,
  now: Date,
): boolean {
  switch (scope.kind) {
    case "all":
      return true;
    case "pinned":
      return note.pinned !== null;
    case "recent":
      return isRecent(note, now);
    case "uncited":
      return note.items.length === 0;
    case "unfiled":
      return folderOf !== undefined && foldersCited(note, folderOf).has(null);
    case "folder":
      return folderOf !== undefined && foldersCited(note, folderOf).has(scope.folderId);
  }
}

// How many notes each scope holds; none for the folders, and for 未分类, until the items are read.
export function countsOf(notes: NoteEntry[], folderOf: FolderOf | undefined, now: Date): Counts {
  const folders = new Map<string, number>();
  let unfiled = 0;
  for (const note of notes) {
    if (folderOf === undefined) {
      break;
    }
    for (const folder of foldersCited(note, folderOf)) {
      if (folder === null) {
        unfiled += 1;
      } else {
        folders.set(folder, (folders.get(folder) ?? 0) + 1);
      }
    }
  }
  return {
    all: notes.length,
    pinned: notes.filter((note) => note.pinned !== null).length,
    recent: notes.filter((note) => isRecent(note, now)).length,
    unfiled,
    uncited: notes.filter((note) => note.items.length === 0).length,
    folders,
  };
}

function later(one: string, other: string): number {
  return Date.parse(other) - Date.parse(one);
}

// The notes of a scope as its list shows them: under 置顶 the one pinned last first, elsewhere
// the one changed last first.
export function notesOf(
  scope: NotesScope,
  notes: NoteEntry[],
  folderOf: FolderOf | undefined,
  now: Date,
): NoteEntry[] {
  const held = notes.filter((note) => holds(scope, note, folderOf, now));
  return scope.kind === "pinned"
    ? held.sort((one, other) => later(one.pinned ?? "", other.pinned ?? ""))
    : held.sort((one, other) => later(one.changed, other.changed));
}

// Whether a note's title holds what the reader typed to narrow the list, whatever its case.
export function titled(note: NoteEntry, typed: string): boolean {
  const sought = typed.trim().toLocaleLowerCase();
  return sought === "" || note.title.toLocaleLowerCase().includes(sought);
}
