import { useEffect } from "react";
import type { NoteEntry } from "./client";
import { MenuItem, Popup, useToggled } from "./menu";
import { noteName, readNotesOnce, useNoteEntries } from "./notelist";
import { showNote } from "./notes";
import { Chevron } from "./signs";
import { useWords, type Words } from "./words";
import "./citedby.css";

// 被 N 篇笔记引用, in the reader's head, where notes cite the item on show: a press opens the note
// beside the reader, in the 笔记 tab, and where more than one cites it a short menu chooses which,
// the one changed last first. Nothing is shown where no note cites it. It counts from the list of
// notes the page holds, which opening an item reads again only where it could not be read: the
// page reads it as it first needs it, and again as it comes back into view (notelist.ts).

const CITED_BY: Words<(count: number) => string> = {
  zh: (count) => `被 ${count} 篇笔记引用`,
  en: (count) => (count === 1 ? "Cited by 1 note" : `Cited by ${count} notes`),
};
// The same, where the bar is narrow.
const CITED_BY_SHORT: Words<(count: number) => string> = {
  zh: (count) => `${count} 篇笔记`,
  en: (count) => (count === 1 ? "1 note" : `${count} notes`),
};
const OPENS: Words<(name: string) => string> = {
  zh: (name) => `在右栏打开笔记《${name}》`,
  en: (name) => `Open the note “${name}” beside the reader`,
};
const NOTES_CITING: Words = { zh: "引用这一篇的笔记", en: "Notes citing this item" };

function citingNotes(notes: NoteEntry[], itemId: string): NoteEntry[] {
  return notes
    .filter((note) => note.items.includes(itemId))
    .sort((one, other) => Date.parse(other.changed) - Date.parse(one.changed));
}

export function CitedBy({ itemId }: { itemId: string }) {
  const say = useWords();
  const notes = useNoteEntries();
  const toggled = useToggled("right");
  useEffect(readNotesOnce, []);
  const citing = notes.state === "ready" ? citingNotes(notes.value, itemId) : [];
  const [first] = citing;
  if (first === undefined) {
    return null;
  }
  const words = (
    <>
      <span className="cited-by-long">{say(CITED_BY)(citing.length)}</span>
      <span className="cited-by-short" aria-hidden="true">
        {say(CITED_BY_SHORT)(citing.length)}
      </span>
    </>
  );
  if (citing.length === 1) {
    const name = noteName(first.title, first.opening, say);
    return (
      <button
        className="quiet cited-by"
        aria-label={say(CITED_BY)(1)}
        title={say(OPENS)(name)}
        onClick={() => showNote(first.id)}
      >
        {words}
      </button>
    );
  }
  return (
    <>
      <button
        className="quiet cited-by"
        aria-label={say(CITED_BY)(citing.length)}
        aria-haspopup="menu"
        {...toggled.control}
      >
        {words}
        <Chevron />
      </button>
      {toggled.opening !== undefined && (
        <Popup
          opening={toggled.opening}
          role="menu"
          label={say(NOTES_CITING)}
          onLeave={toggled.leave}
        >
          {citing.map((note) => (
            <MenuItem
              key={note.id}
              onChoose={() => {
                toggled.leave(false);
                showNote(note.id);
              }}
            >
              <span dir="auto">{noteName(note.title, note.opening, say)}</span>
            </MenuItem>
          ))}
        </Popup>
      )}
    </>
  );
}
