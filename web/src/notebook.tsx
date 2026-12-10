import { useLayoutEffect, useRef, useState } from "react";
import type { Opener } from "./chat";
import type { Citing } from "./citing";
import { ItemHighlights, LibraryHighlights } from "./highlightlists";
import { useOpenedHighlight } from "./highlights";
import { NotedFoot, NotedInto } from "./notedinto";
import { useShownNote, useTurn } from "./notes";
import { NotesPanel } from "./notespanel";
import type { Seat } from "./seat";
import { useWords, type Words } from "./words";
import "./notebook.css";

type Part = "highlights" | "notes";
const PART_NAMES: Record<Part, Words> = {
  highlights: { zh: "高亮", en: "Highlights" },
  notes: { zh: "笔记", en: "Notes" },
};
const PARTS: Words = { zh: "笔记本的内容", en: "Contents of the notebook" };

// Runs when the value becomes another one, not when the component is made with it.
function useChanged<Value>(value: Value, changed: (value: Value) => void): void {
  const seen = useRef(value);
  useLayoutEffect(() => {
    if (seen.current !== value) {
      seen.current = value;
      changed(value);
    }
  }, [value]);
}

// What the column asks of the app when the notebook is asked for from elsewhere: a highlight
// opened from the source, a note asked to be shown, which it is told. The column comes on show with
// the notebook.
export function useNotebookAsked(onAsked: (noteId: string | undefined) => void): void {
  const opened = useOpenedHighlight();
  const shownNote = useShownNote();
  useChanged(opened, (next) => next !== undefined && onAsked(undefined));
  useChanged(shownNote, (next) => next !== undefined && onAsked(next.noteId));
}

// The notebook beside the reader: which note the next excerpt goes into, the reader's highlights,
// of the item on show or of every item, and the notes, and the way to open that note in the notes
// space. It lives as long as the column, so the part chosen stays while items come and go. A turn
// from the notes space to a passage of a note brings the notes on show, the note open in them,
// whether the column was drawn before or is drawn for the turn.
export function NotebookPanel({
  selected,
  seat,
  shown,
  reading,
  citing,
  onOpen,
}: {
  selected: string | undefined;
  seat: Seat | undefined;
  shown: boolean;
  // Whether the reading space is on show, as the app draws the address.
  reading: boolean;
  citing: Citing;
  onOpen: Opener;
}) {
  const say = useWords();
  const [part, setPart] = useState<Part>("highlights");
  const opened = useOpenedHighlight();
  const shownNote = useShownNote();
  useChanged(opened, (next) => next !== undefined && setPart("highlights"));
  useChanged(shownNote, (next) => next !== undefined && setPart("notes"));
  const turned = useTurn();
  useLayoutEffect(() => {
    if (turned !== undefined) {
      setPart("notes");
    }
  }, [turned]);
  const highlightsShown = shown && part === "highlights";

  return (
    <div className="notebook">
      <NotedInto onShow={() => setPart("notes")} />
      <div className="parts seg" role="group" aria-label={say(PARTS)}>
        {(Object.keys(PART_NAMES) as Part[]).map((name) => (
          <button key={name} aria-pressed={part === name} onClick={() => setPart(name)}>
            {say(PART_NAMES[name])}
          </button>
        ))}
      </div>
      <div className="notebook-part" hidden={part !== "highlights"}>
        {selected === undefined ? (
          <LibraryHighlights citing={citing} shown={highlightsShown} onOpen={onOpen} />
        ) : (
          <ItemHighlights
            key={selected}
            itemId={selected}
            seat={seat}
            citing={citing}
            shown={highlightsShown}
          />
        )}
      </div>
      <div className="notebook-part" hidden={part !== "notes"}>
        <NotesPanel seat={seat} reading={reading} citing={citing} onOpen={onOpen} />
      </div>
      <NotedFoot />
    </div>
  );
}
