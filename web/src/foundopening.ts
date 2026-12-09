import { useSyncExternalStore } from "react";
import type { Anchor, Anchors, FoundItem, FoundNote } from "./client";
import { itemLink, noteLink } from "./links";
import { sourceStretch, type Stretch } from "./sentences";
import { chooseSetting, storedSetting } from "./setting";

// What a search opens, each a jump of its own: the window goes to the link, a step of its own in
// the history, so that Back returns to where the search was made. An item opens at the passage
// that holds the words found, which glows there as an opened citation's does, in the words it
// was found in: a hit in the translation shows the translation, one in the source the source.
// A note opens with the words found marked in it. The space that shows either takes what is to
// be done there once it is on show, which may be the first time it is drawn.

export type ItemOpening = { itemId: string; anchors: Anchors };
export type NoteOpening = { noteId: string; words: readonly string[] };

const listeners = new Set<() => void>();
let itemOpening: ItemOpening | undefined;
let noteOpening: NoteOpening | undefined;

function tell(): void {
  listeners.forEach((notify) => notify());
}

function onOpening(notify: () => void): () => void {
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
  };
}

// A hit in a translation is anchored at the stretch of the source its segment translates: the
// passage is narrowed to the sentences of that stretch that the translation's sentence found
// stands for, paired as the reader pairs them, so that the reader glows that sentence.
function translatedAnchor(anchor: Anchor, text: string, sentence: Stretch): Anchor {
  const stretch = sourceStretch(anchor.quote, text, sentence);
  return {
    ...anchor,
    start: anchor.start + stretch.start,
    end: anchor.start + stretch.end,
    quote: [...anchor.quote].slice(stretch.start, stretch.end).join(""),
  };
}

// The words the reader shows a source in are those the passage was found in; both, where it shows
// both, hold either.
function anchorsOpened(found: FoundItem): Anchors | undefined {
  const passage = found.passage;
  if (passage === null) {
    return undefined;
  }
  const { anchor, translation } = passage;
  const setting = storedSetting();
  if (translation === null) {
    if (setting === "translation") {
      chooseSetting("source");
    }
    return [anchor];
  }
  if (setting === "source") {
    chooseSetting("translation");
  }
  return [translatedAnchor(anchor, translation.text, translation.sentence)];
}

export function openFoundItem(found: FoundItem): void {
  const anchors = anchorsOpened(found);
  itemOpening = anchors === undefined ? undefined : { itemId: found.id, anchors };
  tell();
  location.hash = itemLink(found.id);
}

export function openFoundNote(found: FoundNote): void {
  noteOpening = { noteId: found.id, words: found.words };
  tell();
  location.hash = noteLink(found.id);
}

export function useItemOpening(): ItemOpening | undefined {
  return useSyncExternalStore(onOpening, () => itemOpening);
}

// The column took the opening: it is not taken again.
export function tookItemOpening(taken: ItemOpening): void {
  if (itemOpening === taken) {
    itemOpening = undefined;
    tell();
  }
}

export function useNoteOpening(): NoteOpening | undefined {
  return useSyncExternalStore(onOpening, () => noteOpening);
}

// The note's editor in the notes space took the opening, and marks its words: it is not taken
// again.
export function tookNoteOpening(taken: NoteOpening): void {
  if (noteOpening === taken) {
    noteOpening = undefined;
    tell();
  }
}
