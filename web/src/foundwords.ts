import type { Editor } from "@tiptap/react";
import { useContext, useEffect, useRef } from "react";
import { tookNoteOpening, useNoteOpening } from "./foundopening";
import { InSight } from "./menu";
import "./foundwords.css";

// The words a search found in a note, marked in its text in the notes space as the note opens
// from the search: every place the text says one of them, whatever its case, the first brought
// into view. They stay marked until the text is changed or anything is pressed, and while the
// space is on show: a browser may draw a highlight whose words are hidden on other words.

// The name the marks are drawn under (foundwords.css).
const FOUND_WORDS = "found-words";
// How many places are marked at most, so that a word a long note says everywhere is marked
// without holding the page up.
const MOST_MARKED = 500;
// What a reader cannot change of the text, as a citation's chip: what is written there is not the
// note's own words.
const UNWRITTEN = '[contenteditable="false"]';

function escaped(word: string): string {
  return word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

// The places in the editor's text that say one of the words, in the order they stand, none
// within another: the longer word is sought first where one starts another.
function placesOf(root: HTMLElement, words: readonly string[]): Range[] {
  const sought = words
    .filter((word) => word !== "")
    .sort((one, other) => other.length - one.length);
  if (sought.length === 0) {
    return [];
  }
  const pattern = new RegExp(sought.map(escaped).join("|"), "giu");
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const places: Range[] = [];
  for (let node = walker.nextNode(); node !== null; node = walker.nextNode()) {
    if (!(node instanceof Text) || node.parentElement?.closest(UNWRITTEN) !== null) {
      continue;
    }
    for (const match of node.data.matchAll(pattern)) {
      if (places.length >= MOST_MARKED) {
        return places;
      }
      const range = document.createRange();
      range.setStart(node, match.index);
      range.setEnd(node, match.index + match[0].length);
      places.push(range);
    }
  }
  return places;
}

// Marks the words found in the note the editor holds, where the notes space shows it and the
// search opened it.
export function useFoundWordsMarked(noteId: string, inSpace: boolean, editor: Editor): void {
  const inSight = useContext(InSight);
  const opening = useNoteOpening();
  // Ends the marks on show, where there are any.
  const ending = useRef<() => void>(undefined);
  useEffect(() => () => ending.current?.(), []);
  useEffect(() => {
    if (!inSight) {
      ending.current?.();
    }
  }, [inSight]);
  useEffect(() => {
    if (!inSpace || !inSight || opening?.noteId !== noteId) {
      return;
    }
    tookNoteOpening(opening);
    ending.current?.();
    const places = placesOf(editor.view.dom, opening.words);
    if (places.length === 0) {
      return;
    }
    CSS.highlights.set(FOUND_WORDS, new Highlight(...places));
    places[0]?.startContainer.parentElement?.scrollIntoView({ block: "center" });
    const own = new AbortController();
    const ended = () => {
      if (ending.current === ended) {
        ending.current = undefined;
        CSS.highlights.delete(FOUND_WORDS);
        editor.off("update", ended);
        own.abort();
      }
    };
    ending.current = ended;
    editor.on("update", ended);
    addEventListener("pointerdown", ended, { capture: true, signal: own.signal });
  }, [opening, inSight]);
}
