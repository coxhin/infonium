import {
  Component,
  lazy,
  Suspense,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import type { Opener } from "./chat";
import type { Citing } from "./citing";
import type { NoteEntry } from "./client";
import { ADD_TO_NOTE, RETRY } from "./commonwords";
import { reasonOf } from "./loading";
import { RisenQuestion } from "./menu";
import { failureText, onSessions, strandedNotes, useHeld } from "./notekeeping";
import {
  dropNote,
  EMPTY_NOTE,
  makeNote,
  noteLeft,
  noteName,
  openNote,
  rereadNotes,
  useFirstWords,
  useNotes,
  useOpenedNote,
  useOpenings,
} from "./notelist";
import type { Seat } from "./seat";
import { CLOCK, DAY_OF_ANOTHER_YEAR, DAY_OF_THIS_YEAR } from "./when";
import { useOneColumn } from "./windowwidth";
import { FORMAT_LANGUAGES, useWords, type Say, type Words } from "./words";
import "./notes.css";

// The editor is fetched when a note is first opened, here or in the notes space, by one loader
// for both: once fetched it is drawn at once in either. A place with a loader of its own would
// wait for it a moment as it first takes a note from the other, and React would draw the editor
// a while before it puts it on the page, which TipTap takes for an editor never put there: it
// ends that editor, and what the place does with it as it is put on the page fails.
export const NoteEditor = lazy(() => import("./noteeditor"));

// When a note was changed: the day and the time in this year, the date in another. Chinese
// writes the day in figures, 12/3 13:05, and English as the app's other times are told
// (when.tsx): 3 Dec 13:05, and 3 Dec 2025 in another year.
const CHANGED_ZH = new Intl.DateTimeFormat(FORMAT_LANGUAGES.zh, {
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});
const CHANGED_ZH_IN_ANOTHER_YEAR = new Intl.DateTimeFormat(FORMAT_LANGUAGES.zh, {
  dateStyle: "medium",
});
const CHANGED: Words<(date: Date, thisYear: boolean) => string> = {
  zh: (date, thisYear) => (thisYear ? CHANGED_ZH : CHANGED_ZH_IN_ANOTHER_YEAR).format(date),
  en: (date, thisYear) =>
    thisYear
      ? `${DAY_OF_THIS_YEAR.en.format(date)} ${CLOCK.en.format(date)}`
      : DAY_OF_ANOTHER_YEAR.en.format(date),
};
const SOURCES: Words<(count: number) => string> = {
  zh: (count) => (count === 0 ? "没有引文" : `引自 ${count} 篇`),
  en: (count) =>
    count === 0 ? "No citations" : count === 1 ? "Cites 1 item" : `Cites ${count} items`,
};
const CITES_THIS_ITEM: Words = { zh: "· 引自本篇", en: "· Cites this item" };
const DELETE_NOTE: Words<(name: string) => string> = {
  zh: (name) => `删除笔记“${name}”`,
  en: (name) => `Delete the note “${name}”`,
};
const CONFIRM_DELETE_NOTE: Words<(name: string) => string> = {
  zh: (name) => `确认删除笔记“${name}”`,
  en: (name) => `Confirm deleting the note “${name}”`,
};
// The question asked in one column, where a second press of 删除 does not confirm the first.
const DELETE_TITLE: Words = { zh: "删除笔记", en: "Delete note" };
const DELETE_ASKED: Words<(name: string) => string> = {
  zh: (name) => `删除笔记“${name}”？删除后不能恢复。`,
  en: (name) => `Delete the note “${name}”? It cannot be brought back.`,
};
const DELETING: Words = { zh: "删除中…", en: "Deleting…" };
const CONFIRM_DELETE: Words = { zh: "确认删除", en: "Confirm delete" };
const DELETE: Words = { zh: "删除", en: "Delete" };
const NOT_DELETED: Words = { zh: "没有删除：", en: "Not deleted: " };
const NEW_NOTE: Words = { zh: "新建笔记", en: "New note" };
const READING_NOTES: Words = { zh: "正在读取笔记…", en: "Reading the notes…" };
const NOTES_UNREAD: Words = { zh: "笔记没有读到：", en: "The notes could not be read: " };
const NO_NOTES: Words = {
  zh: "还没有笔记。新建一篇，或把摘要、对话和高亮里的内容记到笔记。",
  en: `No notes yet. Start a new one, or press ${ADD_TO_NOTE.en} in a digest, the chat or a highlight.`,
};
const STRANDED: Words = {
  zh: "在别处删除、这里还有未保存内容的笔记",
  en: "Notes deleted elsewhere that hold unsaved writing here",
};
const STRANDED_NOTE: Words = {
  zh: "在别处删除了，这里写的还没有保存",
  en: "Deleted elsewhere; what was written here is not saved yet",
};
const NOTES: Words = { zh: "笔记", en: "Notes" };
const BACK_TO_LIST: Words = { zh: "← 笔记列表", en: "← Notes" };
const EDITOR_FAILED: Words = { zh: "编辑器出错：", en: "The editor failed: " };
const LOADING_EDITOR: Words = { zh: "正在载入编辑器…", en: "Loading the editor…" };
const WRITTEN_IN_SPACE: Words = {
  zh: "这篇笔记正在笔记空间里写。",
  en: "This note is being written in the notes space.",
};

type Doing = { state: "idle" } | { state: "underway" } | { state: "failed"; reason: string };
const IDLE: Doing = { state: "idle" };

function changedText(changed: string, say: Say): string {
  const date = new Date(changed);
  return say(CHANGED)(date, date.getFullYear() === new Date().getFullYear());
}

// What a note is called in the list, and whether that is its title or stands for one.
function useNoteName(entry: NoteEntry): { name: string; titled: boolean } {
  const say = useWords();
  const words = useFirstWords(entry);
  if (entry.title.trim() !== "") {
    return { name: entry.title, titled: true };
  }
  return { name: words === "" ? say(EMPTY_NOTE) : words, titled: false };
}

function NoteRow({ entry, here }: { entry: NoteEntry; here: boolean }) {
  const say = useWords();
  // Removing takes a second press, which confirms the first; in one column the first asks in an
  // action sheet over it instead.
  const [confirming, setConfirming] = useState(false);
  const [asking, setAsking] = useState(false);
  const removeButton = useRef<HTMLButtonElement>(null);
  const oneColumn = useOneColumn();
  const { name, titled } = useNoteName(entry);
  const [removing, setRemoving] = useState<Doing>(IDLE);

  function drop() {
    setRemoving({ state: "underway" });
    dropNote(entry.id).catch((error: unknown) => {
      setConfirming(false);
      setRemoving({ state: "failed", reason: failureText(error) });
    });
  }

  function remove() {
    if (oneColumn) {
      setAsking(true);
    } else if (!confirming) {
      setConfirming(true);
    } else {
      drop();
    }
  }

  return (
    <li data-here={here} data-note={entry.id}>
      <button className="open" onClick={() => openNote(entry.id)}>
        <span className={titled ? "name" : "name untitled"}>{name}</span>
        <small>
          {changedText(entry.changed, say)} · {say(SOURCES)(entry.items.length)}
          {here && <span className="here"> {say(CITES_THIS_ITEM)}</span>}
        </small>
      </button>
      <button
        ref={removeButton}
        className="remove quiet"
        aria-label={confirming ? say(CONFIRM_DELETE_NOTE)(name) : say(DELETE_NOTE)(name)}
        data-confirming={confirming}
        disabled={removing.state === "underway"}
        onClick={remove}
        onBlur={() => setConfirming(false)}
      >
        {removing.state === "underway"
          ? say(DELETING)
          : confirming
            ? say(CONFIRM_DELETE)
            : say(DELETE)}
      </button>
      {asking && oneColumn && (
        <RisenQuestion
          opener={removeButton}
          label={say(DELETE_TITLE)}
          onLeave={(refocus) => {
            setAsking(false);
            if (refocus) {
              removeButton.current?.focus();
            }
          }}
        >
          <p>{say(DELETE_ASKED)(name)}</p>
          <div className="choices">
            <button
              className="danger"
              onClick={() => {
                setAsking(false);
                drop();
              }}
            >
              {say(DELETE)}
            </button>
          </div>
        </RisenQuestion>
      )}
      {removing.state === "failed" && (
        <p className="status failed" role="alert">
          {say(NOT_DELETED)}
          {removing.reason}
        </p>
      )}
    </li>
  );
}

function NoteList({ seat }: { seat: Seat | undefined }) {
  const say = useWords();
  const notes = useNotes();
  const stranded = useSyncExternalStore(onSessions, strandedNotes);
  const list = useRef<HTMLDivElement>(null);
  // Back from a note, the keyboard is given to that note's row, or else to the first control.
  const ready = notes.state === "ready";
  useEffect(() => {
    const leftNote = noteLeft();
    if (ready && leftNote !== undefined && document.activeElement === document.body) {
      const row = list.current?.querySelector<HTMLButtonElement>(
        `[data-note="${leftNote}"] .open`,
      );
      (row ?? list.current?.querySelector("button"))?.focus();
    }
  }, [ready]);

  return (
    <div className="notes" ref={list}>
      <header>
        <button onClick={makeNote}>{say(NEW_NOTE)}</button>
      </header>
      {notes.state === "loading" && <p className="status">{say(READING_NOTES)}</p>}
      {notes.state === "failed" && (
        <p className="status failed">
          {say(NOTES_UNREAD)}
          {notes.reason}
          <button onClick={rereadNotes}>{say(RETRY)}</button>
        </p>
      )}
      {notes.state === "ready" && notes.value.length === 0 && (
        <p className="status">{say(NO_NOTES)}</p>
      )}
      {stranded.length > 0 && (
        <ul aria-label={say(STRANDED)} className="stranded">
          {stranded.map(({ noteId, text }) => (
            <li key={noteId} data-note={noteId}>
              <button className="open" onClick={() => openNote(noteId)}>
                <span className="name">{noteName(text.title, text.markdown, say)}</span>
                <small>{say(STRANDED_NOTE)}</small>
              </button>
            </li>
          ))}
        </ul>
      )}
      {notes.state === "ready" && notes.value.length > 0 && (
        <ul aria-label={say(NOTES)}>
          {notes.value.map((entry) => (
            <NoteRow
              key={entry.id}
              entry={entry}
              here={seat !== undefined && entry.items.includes(seat.itemId)}
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function EditorFailure({ reason }: { reason: string }) {
  const say = useWords();
  return (
    <>
      {say(EDITOR_FAILED)}
      {reason}
    </>
  );
}

// A note's editor, in the notebook and in the notes space: one that could not be fetched, or
// failed while it was on show, is replaced by why, framed as the place it stands in frames it. A
// place that draws more of the note than the editor is told that it failed.
export class EditorBoundary extends Component<
  { children: ReactNode; failed: (why: ReactNode) => ReactNode; onFailed?: () => void },
  { reason: string | undefined }
> {
  state: { reason: string | undefined } = { reason: undefined };

  static getDerivedStateFromError(error: unknown): { reason: string } {
    return { reason: reasonOf(error) };
  }

  componentDidCatch(): void {
    this.props.onFailed?.();
  }

  render(): ReactNode {
    return this.state.reason === undefined
      ? this.props.children
      : this.props.failed(<EditorFailure reason={this.state.reason} />);
  }
}

// The notes of the library, in the notebook: a list of them, and the one that is open, in its
// editor. A link of a note that leads to a passage is shown through the column's citing where
// the passage lies in the item on show, and by opening its item otherwise. A note open here and in
// the notes space is written in one of the two: here while the reading space is on show, or while
// the notes space has not taken it.
export function NotesPanel({
  seat,
  reading,
  citing,
  onOpen,
}: {
  seat: Seat | undefined;
  reading: boolean;
  citing: Citing;
  onOpen: Opener;
}) {
  const say = useWords();
  const opened = useOpenedNote();
  const openings = useOpenings();
  const held = useHeld("side", opened, reading);
  if (opened === undefined) {
    return <NoteList seat={seat} />;
  }
  if (!held) {
    return <p className="status notes-waiting">{say(WRITTEN_IN_SPACE)}</p>;
  }
  // An editor that failed says why, with the way back to the list.
  return (
    <EditorBoundary
      key={openings}
      failed={(why) => (
        <div className="notes">
          <button className="quiet" onClick={() => openNote(undefined)}>
            {say(BACK_TO_LIST)}
          </button>
          <p className="status failed">{why}</p>
        </div>
      )}
    >
      <Suspense fallback={<p className="status notes-waiting">{say(LOADING_EDITOR)}</p>}>
        <NoteEditor noteId={opened} place={{ kind: "side", seat, citing, onOpen }} />
      </Suspense>
    </EditorBoundary>
  );
}
