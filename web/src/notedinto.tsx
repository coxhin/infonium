import type { NoteEntry } from "./client";
import { noteLink } from "./links";
import { MenuItem, Popup, useToggled } from "./menu";
import { currentId, textOf, useSession } from "./notekeeping";
import { makeNote, noteName, openNote, useNoteEntries } from "./notelist";
import { useNotedNext } from "./notes";
import { useWords, type Say, type Words } from "./words";
import "./notedinto.css";

// The head and the foot of the notebook beside the reader: which note the next excerpt goes into,
// with the ways to choose another note or make one, and the way to open that note in the notes
// space, at the place it is at in its text (jump ①).

const NOTED_INTO: Words = { zh: "记到：", en: "Adding to: " };
const NAMED: Words<(name: string) => string> = {
  zh: (name) => `《${name}》`,
  en: (name) => `“${name}”`,
};
const NEW_ONE: Words = { zh: "一篇新笔记", en: "a new note" };
const CHANGE: Words = { zh: "换一篇", en: "Change" };
const CHANGE_LABEL: Words = { zh: "换一篇笔记来记", en: "Add to another note" };
const NOTES_TO_CHOOSE: Words = { zh: "记到哪篇笔记", en: "Note to add to" };
const CHANGED_LATELY: Words = { zh: "最近改过的", en: "Changed lately" };
const NEW: Words = { zh: "新建", en: "New" };
const NEW_LABEL: Words = { zh: "新建一篇笔记来记", en: "Start a new note to add to" };
const OPEN_IN_SPACE: Words = { zh: "在笔记空间打开", en: "Open in Notes" };
const OPEN_IN_SPACE_LABEL: Words<(name: string) => string> = {
  zh: (name) => `在笔记空间打开《${name}》`,
  en: (name) => `Open “${name}” in Notes`,
};
// How many of the notes changed last the menu offers; the list of notes below offers every one.
const OFFERED = 12;

type Target = { noteId: string; name: string; born: boolean } | undefined;

// The note the next excerpt goes into, what it is called, and whether the library holds it yet. A
// note an excerpt went into last that is gone is no target: a new note is made for the next.
function useTarget(say: Say): Target {
  const next = useNotedNext();
  const session = useSession(next ?? "");
  const notes = useNoteEntries();
  if (next === undefined) {
    return undefined;
  }
  const noteId = currentId(next);
  if (session?.state === "ready") {
    const text = textOf(session);
    return { noteId, name: noteName(text.title, text.markdown, say), born: !session.unborn };
  }
  const entry =
    notes.state === "ready" ? notes.value.find((one) => one.id === noteId) : undefined;
  if (entry !== undefined) {
    return { noteId, name: noteName(entry.title, entry.opening, say), born: true };
  }
  return notes.state === "ready" ? undefined : { noteId, name: "…", born: true };
}

// The notes changed last, the target among them wherever it stands.
function offered(entries: NoteEntry[], target: Target): NoteEntry[] {
  const latest = [...entries]
    .sort((one, other) => Date.parse(other.changed) - Date.parse(one.changed))
    .slice(0, OFFERED);
  const held = entries.find((entry) => entry.id === target?.noteId);
  return held === undefined || latest.includes(held) ? latest : [held, ...latest];
}

// 记到：《title》, with 换一篇 and 新建. Either opens the note it gives below, as the list of
// notes does; the reader is told so by onShow, which brings the notes on show.
export function NotedInto({ onShow }: { onShow: () => void }) {
  const say = useWords();
  const target = useTarget(say);
  const notes = useNoteEntries();
  const toggled = useToggled("right");
  const choices = notes.state === "ready" ? offered(notes.value, target) : [];

  function choose(noteId: string) {
    toggled.leave(false);
    openNote(noteId);
    onShow();
  }

  return (
    <div className="noted-into">
      <p>
        <span className="noted-into-words">{say(NOTED_INTO)}</span>
        <span className="noted-into-name" dir="auto">
          {target === undefined ? say(NEW_ONE) : say(NAMED)(target.name)}
        </span>
      </p>
      {choices.length > 0 && (
        <button
          className="quiet"
          aria-label={say(CHANGE_LABEL)}
          aria-haspopup="menu"
          {...toggled.control}
        >
          {say(CHANGE)}
        </button>
      )}
      <button
        className="quiet"
        aria-label={say(NEW_LABEL)}
        onClick={() => {
          makeNote();
          onShow();
        }}
      >
        {say(NEW)}
      </button>
      {toggled.opening !== undefined && (
        <Popup
          opening={toggled.opening}
          role="menu"
          label={say(NOTES_TO_CHOOSE)}
          onLeave={toggled.leave}
        >
          <p className="menu-heading" aria-hidden="true">
            {say(CHANGED_LATELY)}
          </p>
          {choices.map((entry) => (
            <MenuItem
              key={entry.id}
              checked={entry.id === target?.noteId}
              onChoose={() => choose(entry.id)}
            >
              <span dir="auto">{noteName(entry.title, entry.opening, say)}</span>
            </MenuItem>
          ))}
        </Popup>
      )}
    </div>
  );
}

// 在笔记空间打开 →: the note the next excerpt goes into, in the notes space, once the library
// holds it.
export function NotedFoot() {
  const say = useWords();
  const target = useTarget(say);
  if (target === undefined || !target.born) {
    return null;
  }
  return (
    <p className="noted-foot">
      <a href={noteLink(target.noteId)} aria-label={say(OPEN_IN_SPACE_LABEL)(target.name)}>
        {say(OPEN_IN_SPACE)} <span aria-hidden="true">→</span>
      </a>
    </p>
  );
}
