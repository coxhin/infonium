import { Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { Folder, ItemEntry, NoteEntry } from "./client";
import { RETRY } from "./commonwords";
import { SpaceHighlights } from "./highlightlists";
import { Interruption } from "./interruption";
import { addressLink, addressNow, noteLink, type NotesScope } from "./links";
import type { Watched } from "./loading";
import { byName } from "./nameorder";
import { NoteMenu, PinPress } from "./noteactions";
import type { EditorPlace } from "./noteeditor";
import {
  blankAndUnborn,
  currentId,
  forget,
  onBorn,
  textOf,
  unbornNote,
  useHeld,
  useSession,
} from "./notekeeping";
import { dropNote, noteName, rereadNotes, startWriting, useNoteEntries } from "./notelist";
import { firstSentence } from "./notemarkdown";
import { putAtCursor, turnToReading, useShownNote, type PutDown } from "./notes";
import {
  countsOf,
  folderOfItems,
  notesOf,
  RECENT_DAYS,
  titled,
  type Counts,
  type FolderOf,
} from "./notescopes";
import { CitedSources, citedItems, type Opening } from "./notesources";
import { EditorBoundary, NoteEditor } from "./notespanel";
import { LayerBack, LayerBar, LayerInSight, PhoneHome, usePhoneLayers } from "./phone";
import { glowOver } from "./readerglow";
import { uncovered } from "./scrolling";
import { SheetHandle, useSheet } from "./sheet";
import { Sign } from "./signs";
import { moveSpace, notesListAddress, type NotesState } from "./spaces";
import { hashNow, replaceAddress, stepInto, unaddressedNow, useUnaddressed } from "./stepping";
import { TabRow } from "./tabrow";
import { Moment, toldDay, useNow } from "./when";
import { isOneColumn } from "./windowwidth";
import { useWords, type Say, type Words } from "./words";
import "./notesspace.css";

// The notes space: in the sidebar its scopes, each with how many notes it holds; right of the
// sidebar the notes of the scope in a list column, the note open in its editor at the width of the
// reader's text, and beside it what the note cites and the library's highlights. A citation pressed
// in the note is looked at beside it first; its item is opened in the reading space from there
// (jump ②). On the phone the space is the notes tab: its scopes are the first layer, under ＋,
// which makes a note; the list of a scope the second; the note open with its sheet at the foot,
// the third.

const SCOPE_NAMES: Record<Exclude<NotesScope["kind"], "folder">, Words> = {
  all: { zh: "全部笔记", en: "All notes" },
  pinned: { zh: "置顶", en: "Pinned" },
  recent: { zh: "最近", en: "Recent" },
  unfiled: { zh: "未分类", en: "Unfiled" },
  uncited: { zh: "没有引用", en: "Citing nothing" },
};
// What each scope holds, said where the pointer finds a scope.
const SCOPE_TOLD: Record<Exclude<NotesScope["kind"], "folder">, Words> = {
  all: { zh: "文库里的每一篇笔记", en: "Every note of the library" },
  pinned: { zh: "置顶的笔记，最后置顶的在前", en: "Pinned notes, the one pinned last first" },
  recent: {
    zh: `最近 ${RECENT_DAYS} 天改过的笔记`,
    en: `Notes changed in the last ${RECENT_DAYS} days`,
  },
  unfiled: {
    zh: "引用了不在任何分类里的来源的笔记",
    en: "Notes citing an item that is in no folder",
  },
  uncited: { zh: "一处引文也没有的笔记", en: "Notes that cite no passage" },
};
const FOLDER_TOLD: Words<(name: string) => string> = {
  zh: (name) => `引用了分类“${name}”里的来源的笔记`,
  en: (name) => `Notes citing an item in the folder “${name}”`,
};
const BY_FOLDER: Words = { zh: "按引用的分类", en: "By the folders cited" };
const FOLDER: Words = { zh: "分类", en: "Folder" };
const NOTES_SCOPES: Words = { zh: "笔记的范围", en: "Scopes of notes" };
const NEW: Words = { zh: "＋ 新建", en: "＋ New" };
const NEW_NOTE: Words = { zh: "新建笔记", en: "New note" };
const FILTER: Words = { zh: "按标题筛选…", en: "Filter by title…" };
const FILTER_LABEL: Words = { zh: "按标题筛选笔记", en: "Filter the notes by title" };
const CITES: Words<(count: number) => string> = {
  zh: (count) => (count === 0 ? "没有引用" : `引用 ${count} 篇`),
  en: (count) =>
    count === 0 ? "Cites nothing" : count === 1 ? "Cites 1 item" : `Cites ${count} items`,
};
const UNTITLED: Words = { zh: "无题笔记", en: "Untitled note" };
const BEING_MADE: Words = { zh: "新笔记，还没有保存", en: "New note, not saved yet" };
const READING_NOTES: Words = { zh: "正在读取笔记…", en: "Reading the notes…" };
const NOTES_UNREAD: Words = { zh: "笔记没有读到：", en: "The notes could not be read: " };
const READING_ITEMS: Words = {
  zh: "正在读取来源，读完才知道哪些笔记在这里。",
  en: "Reading the items, which tell which notes are here.",
};
const ITEMS_UNREAD: Words = {
  zh: "这里的笔记还列不出来，因为来源没有读到：",
  en: "The notes here cannot be listed yet, because the items could not be read: ",
};
const EMPTY: Record<NotesScope["kind"], Words> = {
  all: {
    zh: "还没有笔记。按「＋ 新建」写一篇，或在阅读时把摘要、对话和高亮记到笔记。",
    en: "No notes yet. Press ＋ New to write one, or add a digest, an answer or a highlight to a note while reading.",
  },
  pinned: {
    zh: "还没有置顶的笔记。打开一篇，按头上的「置顶」。",
    en: "No note is pinned. Open one and press Pin in its head.",
  },
  recent: {
    zh: `最近 ${RECENT_DAYS} 天没有改过笔记。`,
    en: `No note was changed in the last ${RECENT_DAYS} days.`,
  },
  unfiled: {
    zh: "没有笔记引用不在分类里的来源。",
    en: "No note cites an item that is in no folder.",
  },
  uncited: { zh: "每一篇笔记都有引用。", en: "Every note cites a passage." },
  folder: {
    zh: "没有笔记引用这个分类里的来源。",
    en: "No note cites an item in this folder.",
  },
};
const NO_MATCH: Words<(typed: string) => string> = {
  zh: (typed) => `没有标题含“${typed}”的笔记。`,
  en: (typed) => `No note has “${typed}” in its title.`,
};
const NOTES_LIST: Words<(scope: string) => string> = {
  zh: (scope) => `${scope}：笔记`,
  en: (scope) => `${scope}: notes`,
};
const NOTHING_OPEN: Words = {
  zh: "从列表里打开一篇笔记，或按「＋ 新建」写一篇。",
  en: "Open a note from the list, or press ＋ New to write one.",
};
const WRITTEN_BESIDE: Words = {
  zh: "这篇笔记正在阅读空间的右栏里写。",
  en: "This note is being written beside the reader.",
};
const LOADING_EDITOR: Words = { zh: "正在载入编辑器…", en: "Loading the editor…" };
const BESIDE: Words = { zh: "笔记引用的来源和库里的高亮", en: "Sources the note cites, and highlights" };
const NOTHING_BESIDE: Words = {
  zh: "打开一篇笔记后，这里列出它引用的来源和库里的高亮。",
  en: "Once a note is open, the sources it cites and the library's highlights are listed here.",
};
type Tab = "sources" | "highlights";
const TAB_NAMES: Record<Tab, Words> = {
  sources: { zh: "引用的来源", en: "Sources cited" },
  highlights: { zh: "高亮", en: "Highlights" },
};
const READING_NOTE: Words = { zh: "正在读取笔记…", en: "Reading the note…" };
const NOTE_UNOPENED: Words = { zh: "打不开这篇笔记。", en: "This note could not be opened." };
// What takes the keyboard back from the sheet, as Escape collapses it, where nothing in the note
// held it before: the note's text.
const NOTE_TEXT = ".notes-middle .note-text";

// Scrolls the window so that a citation in the note stands in the middle of what it shows of the
// note uncovered, under the note's head and above the sheet.
function bringIntoRoom(element: Element): void {
  const { top, foot } = uncovered(element, null);
  const place = element.getBoundingClientRect();
  scrollBy({
    top: place.top - top - Math.max(0, (foot - top - place.height) / 2),
    behavior: "instant",
  });
}

// Where a passage was pressed: its citation in the note, or the passage in 引用的来源.
type Pressed = {
  opening: number;
  passageId: string | undefined;
  from: "note" | "sources";
};

function sameScope(one: NotesScope, other: NotesScope): boolean {
  return (
    one.kind === other.kind &&
    (one.kind !== "folder" || other.kind !== "folder" || one.folderId === other.folderId)
  );
}

function foldersOf(folders: Watched<Folder[]>): Folder[] {
  return folders.loaded.state === "ready"
    ? [...folders.loaded.value].sort((one, other) => byName(one.name, other.name))
    : [];
}

// The name of a scope, as the list of its notes and the way back to that list say it.
export function notesScopeName(scope: NotesScope, folders: Folder[], say: Say): string {
  return scope.kind === "folder"
    ? (folders.find((folder) => folder.id === scope.folderId)?.name ?? say(FOLDER))
    : say(SCOPE_NAMES[scope.kind]);
}

// The folder of each item, once the items are read.
function useFolderOf(entries: Watched<ItemEntry[]>): FolderOf | undefined {
  const loaded = entries.loaded;
  return useMemo(
    () => (loaded.state === "ready" ? folderOfItems(loaded.value) : undefined),
    [loaded],
  );
}

function scopeCount(scope: NotesScope, counts: Counts | undefined): number | undefined {
  if (counts === undefined) {
    return undefined;
  }
  return scope.kind === "folder" ? (counts.folders.get(scope.folderId) ?? 0) : counts[scope.kind];
}

// One scope, as a row that selects it, marked while it is selected, with how many notes it holds
// where any. On the phone, the notes tab's first layer, a row is a link to the scope's list, a
// layer further in.
function ScopeRow({
  scope,
  name,
  told,
  count,
  state,
}: {
  scope: NotesScope;
  name: string;
  told: string;
  count: number | undefined;
  state: NotesState;
}) {
  const layers = usePhoneLayers();
  const named = (
    <>
      <span className="notes-scope-name">{name}</span>
      {count !== undefined && count > 0 && <small>{count}</small>}
    </>
  );
  return (
    <li>
      {layers === undefined ? (
        <button
          className="notes-scope"
          title={told}
          aria-current={sameScope(scope, state.scope) ? "true" : undefined}
          onClick={() => state.select(scope)}
        >
          {named}
        </button>
      ) : (
        <a
          className="notes-scope"
          href={addressLink({ page: "notes", place: { kind: "scope", scope } })}
        >
          {named}
          <Sign of="onward" />
        </a>
      )}
    </li>
  );
}

// The notes space's part of the sidebar: its scopes, each folder among them, each with how many
// notes it holds. A note that cites items in two folders counts in both.
export function NotesNav({
  state,
  folders,
  entries,
}: {
  // The space's place and how its scope is chosen.
  state: NotesState;
  // The library's folders, read once above the spaces.
  folders: Watched<Folder[]>;
  // The library's items, whose folders tell which folders a note's cited items are in.
  entries: Watched<ItemEntry[]>;
}) {
  const say = useWords();
  const named = foldersOf(folders);
  const notes = useNoteEntries();
  const folderOf = useFolderOf(entries);
  const now = useNow();
  const counts = notes.state === "ready" ? countsOf(notes.value, folderOf, now) : undefined;
  const row = (kind: Exclude<NotesScope["kind"], "folder">) => (
    <ScopeRow
      key={kind}
      scope={{ kind }}
      name={say(SCOPE_NAMES[kind])}
      told={say(SCOPE_TOLD[kind])}
      count={scopeCount({ kind }, counts)}
      state={state}
    />
  );
  return (
    <div className="notes-nav" role="group" aria-label={say(NOTES_SCOPES)}>
      <ul>{(["all", "pinned", "recent"] as const).map(row)}</ul>
      <h2>{say(BY_FOLDER)}</h2>
      <ul>
        {named.map((folder) => (
          <ScopeRow
            key={folder.id}
            scope={{ kind: "folder", folderId: folder.id }}
            name={folder.name}
            told={say(FOLDER_TOLD)(folder.name)}
            count={
              folderOf === undefined
                ? undefined
                : scopeCount({ kind: "folder", folderId: folder.id }, counts)
            }
            state={state}
          />
        ))}
        {(["unfiled", "uncited"] as const).map(row)}
      </ul>
    </div>
  );
}

// A note of the list: its title, its first sentence, and how many items it cites and when it was
// changed; a link that opens it.
function NoteRow({ entry, open, now }: { entry: NoteEntry; open: boolean; now: Date }) {
  const say = useWords();
  const sentence = firstSentence(entry.opening);
  const hasTitle = entry.title.trim() !== "";
  return (
    <li>
      <a
        className="notes-row"
        href={noteLink(entry.id)}
        aria-current={open ? "page" : undefined}
      >
        <span className={hasTitle ? "name" : "name untitled"} dir="auto">
          {hasTitle ? entry.title : say(UNTITLED)}
        </span>
        {sentence !== "" && (
          <span className="sentence" dir="auto">
            {sentence}
          </span>
        )}
        <small>
          {say(CITES)(entry.items.length)} ·{" "}
          <Moment at={entry.changed} told={toldDay(entry.changed, now, say)} />
        </small>
      </a>
    </li>
  );
}

// The note being made by ＋ 新建, until the library keeps it: open, and listed first. On the phone,
// where it is listed while it is not on show, its row is a press that shows it again.
function DraftRow({ noteId, onOpen }: { noteId: string; onOpen: (() => void) | undefined }) {
  const say = useWords();
  const session = useSession(noteId);
  const text = session?.state === "ready" ? textOf(session) : undefined;
  const title = text?.title.trim() ?? "";
  const told = (
    <>
      <span className={title === "" ? "name untitled" : "name"} dir="auto">
        {title === "" ? say(UNTITLED) : title}
      </span>
      <small>{say(BEING_MADE)}</small>
    </>
  );
  return (
    <li>
      {onOpen === undefined ? (
        <span className="notes-row" aria-current="page">
          {told}
        </span>
      ) : (
        <button type="button" className="notes-row" onClick={onOpen}>
          {told}
        </button>
      )}
    </li>
  );
}

// What a scope that rests on the items says until they are read: that they are being read, that
// the service does not answer and is asked again, or why they could not be read, with 重试.
function ItemsAwaited({ entries }: { entries: Watched<ItemEntry[]> }) {
  const say = useWords();
  if (entries.loaded.state === "failed") {
    return (
      <p className="status failed">
        {say(ITEMS_UNREAD)}
        {entries.loaded.reason}
        <button onClick={() => entries.readNow()}>{say(RETRY)}</button>
      </p>
    );
  }
  return entries.interrupted ? (
    <Interruption refusal={entries.refusal} />
  ) : (
    <p className="status">{say(READING_ITEMS)}</p>
  );
}

// The list column: the scope's name and ＋ 新建, the box that narrows the list by title, and the
// notes of the scope. The note made by ＋ 新建 is listed first while it is open, whatever the
// scope and the box hold.
function NotesList({
  state,
  scopeTitle,
  entries,
  folderOf,
  draft,
  made,
  shownId,
  onNew,
  onDraft,
}: {
  state: NotesState;
  scopeTitle: string;
  // The library's items, which a folder and 未分类 rest on.
  entries: Watched<ItemEntry[]>;
  folderOf: FolderOf | undefined;
  draft: string | undefined;
  made: string | undefined;
  shownId: string | undefined;
  onNew: () => void;
  // Shows the note being made again, where it is listed while it is not on show.
  onDraft: (() => void) | undefined;
}) {
  const say = useWords();
  const notes = useNoteEntries();
  const now = useNow();
  const [typed, setTyped] = useState("");
  const waitsForItems =
    folderOf === undefined && (state.scope.kind === "folder" || state.scope.kind === "unfiled");
  const inScope =
    notes.state === "ready" ? notesOf(state.scope, notes.value, folderOf, now) : [];
  const listed = inScope.filter((entry) => titled(entry, typed));
  const madeEntry =
    made === undefined || notes.state !== "ready"
      ? undefined
      : notes.value.find((entry) => entry.id === currentId(made));
  const rows =
    madeEntry !== undefined && !listed.includes(madeEntry) ? [madeEntry, ...listed] : listed;
  const drafting = draft !== undefined && currentId(draft) === draft ? draft : undefined;
  const layers = usePhoneLayers();
  return (
    <section className="notes-list" aria-label={say(NOTES_LIST)(scopeTitle)}>
      <LayerBar to="home">
        <button
          className="icon notes-add"
          aria-label={say(NEW_NOTE)}
          title={say(NEW_NOTE)}
          onClick={onNew}
        >
          <Sign of="add" />
        </button>
      </LayerBar>
      <header>
        <h2>{scopeTitle}</h2>
        {layers === undefined && (
          <button className="quiet notes-new" aria-label={say(NEW_NOTE)} onClick={onNew}>
            {say(NEW)}
          </button>
        )}
      </header>
      <input
        type="search"
        className="notes-filter"
        placeholder={say(FILTER)}
        aria-label={say(FILTER_LABEL)}
        value={typed}
        onChange={(event) => setTyped(event.target.value)}
      />
      {notes.state === "loading" && <p className="status">{say(READING_NOTES)}</p>}
      {notes.state === "failed" && (
        <p className="status failed">
          {say(NOTES_UNREAD)}
          {notes.reason}
          <button onClick={rereadNotes}>{say(RETRY)}</button>
        </p>
      )}
      {notes.state === "ready" && waitsForItems && <ItemsAwaited entries={entries} />}
      {(rows.length > 0 || drafting !== undefined) && (
        <ul>
          {drafting !== undefined && <DraftRow noteId={drafting} onOpen={onDraft} />}
          {rows.map((entry) => (
            <NoteRow key={entry.id} entry={entry} open={entry.id === shownId} now={now} />
          ))}
        </ul>
      )}
      {notes.state === "ready" && !waitsForItems && rows.length === 0 && drafting === undefined && (
        <p className="status">
          {inScope.length === 0 ? say(EMPTY[state.scope.kind]) : say(NO_MATCH)(typed.trim())}
        </p>
      )}
    </section>
  );
}

// The note open in the space, and the count of openings, which tells an editor made for another
// note from the same one going by its own id once it is kept.
function useOpenings(shown: string | undefined): number {
  const shownId = shown === undefined ? undefined : currentId(shown);
  const [opened, setOpened] = useState({ noteId: shownId, count: 0 });
  const before = opened.noteId === undefined ? undefined : currentId(opened.noteId);
  if (before !== shownId) {
    setOpened({ noteId: shownId, count: opened.count + 1 });
  }
  return opened.count;
}

// Everything of the notes space right of the sidebar: the list column, the note open, and what
// stands beside it.
export function NotesSpace({
  state,
  folders,
  entries,
}: {
  // The space's place and how its scope is chosen.
  state: NotesState;
  // The library's folders, read once above the spaces.
  folders: Watched<Folder[]>;
  // The library's items, whose folders tell which folders a note's cited items are in.
  entries: Watched<ItemEntry[]>;
}) {
  const say = useWords();
  const layers = usePhoneLayers();
  const folderOf = useFolderOf(entries);
  const notes = useNoteEntries();
  // The note ＋ 新建 started, open until the library keeps it and the address names it, and how
  // its address is to come: in place of the scope's, where ＋ 新建 took a step to it from an open
  // note, or as a step of its own. On the phone ＋ takes a step of its own to it, which shows it
  // while the window is at that step.
  const [draft, setDraft] = useState<string>();
  const drafted = useRef<{ noteId: string; stepped: boolean } | undefined>(undefined);
  // The note made by ＋ 新建 in this visit, which stays listed until another is opened.
  const [made, setMade] = useState<string>();
  const unaddressed = useUnaddressed();
  const making = layers !== undefined && unaddressed === "note";
  const shown = (layers === undefined || making ? draft : undefined) ?? state.open;
  const shownId = shown === undefined ? undefined : currentId(shown);
  const openings = useOpenings(shown);
  const [pressed, setPressed] = useState<Pressed>({
    opening: openings,
    passageId: undefined,
    from: "note",
  });
  const pressedNow = pressed.opening === openings ? pressed.passageId : undefined;
  // The opening whose editor failed. The note is read by its editor, so for that opening what it
  // cites is never read.
  const [failedOpening, setFailedOpening] = useState<number>();
  const editorFailed = failedOpening === openings;
  const [tab, setTab] = useState<Tab>("sources");
  // In one column what stands beside the note is a sheet at the window's foot, which a tab pressed
  // in its bar opens at half height, another tab pressed changes the tab at the height it is at,
  // and the tab on show pressed again collapses.
  const sheet = useSheet(layers?.layer === 3 && state.shown && shown !== undefined, NOTE_TEXT);
  const held = useHeld("space", shown, state.shown);
  const session = useSession(shown ?? "");
  const items = useMemo(
    () => (session?.state === "ready" ? citedItems(session) : undefined),
    [session],
  );
  const scopeTitle = notesScopeName(state.scope, foldersOf(folders), say);

  // The notes are read as the space is drawn, the first time it is shown. Shown again, it asks
  // nothing of the service: a note written or pinned in this page, beside the reader as here, is
  // in the list as it is kept or pinned (notelist.ts).
  useEffect(rereadNotes, []);

  // A note made by ＋ 新建 that the library keeps takes its address, as one opened from the list.
  // On the phone it does so where it is on show, or where its tab was left for another while it
  // was; one left within its tab is listed by its own row once it is kept, and the window stays
  // where it is.
  useEffect(
    () =>
      onBorn((unborn, noteId) => {
        const making = drafted.current;
        const followed =
          making?.noteId === unborn &&
          (!isOneColumn() || unaddressedNow() === "note" || addressNow().page !== "notes");
        if (followed) {
          moveSpace(
            { page: "notes", place: { kind: "note", noteId } },
            making.stepped ? "replace" : "push",
          );
        } else {
          setDraft((now) => (now === unborn ? undefined : now));
        }
      }),
    [],
  );

  // Once the address names the note made, it is open as any other; another note opened instead
  // leaves it, and forgets it where nothing was written in it.
  useEffect(() => {
    if (state.open === undefined) {
      return;
    }
    if (draft !== undefined && state.open !== currentId(draft) && blankAndUnborn(draft)) {
      forget(draft);
    }
    setDraft(undefined);
    drafted.current = undefined;
    if (made !== undefined && currentId(made) !== state.open) {
      setMade(undefined);
    }
  }, [state.open]);

  // On the phone the step of the note being made is gone, as by back, ‹ or another tab: the note
  // goes from sight, and is forgotten where nothing was written in it. One written in stays the
  // note being made until the library keeps it, listed first, so that its row, or the notice of an
  // ended session, shows it again. Left within the tab, it takes no address once it is kept,
  // which would take the window back to it; left for another tab, the tab is kept at it once it
  // is, for when the window comes back. The window's own address tells which: it has moved as the
  // step is left, before the space hears that it is shown or not.
  useEffect(() => {
    if (layers === undefined || making || draft === undefined || state.open !== undefined) {
      return;
    }
    if (blankAndUnborn(draft)) {
      forget(draft);
      setDraft(undefined);
      drafted.current = undefined;
      return;
    }
    if (addressNow().page === "notes") {
      drafted.current = undefined;
    }
    if (!unbornNote(draft)) {
      setDraft(undefined);
    }
  }, [making]);

  // Back in the tab with the note being made not on show, the window stays where it is as the
  // library keeps it.
  useEffect(() => {
    if (layers !== undefined && state.shown && !making) {
      drafted.current = undefined;
    }
  }, [state.shown]);

  // Laid out for a computer, a note being made that the phone listed is shown as ＋ 新建 shows
  // one there, and takes its address once it is kept.
  useEffect(() => {
    if (layers === undefined && draft !== undefined && unbornNote(draft)) {
      drafted.current ??= { noteId: draft, stepped: false };
    }
  }, [layers === undefined]);

  // The note the notice of an ended session asks to show, where the library does not keep it yet:
  // on the phone the tab shows it as the note being made, once the tab is on show (app.tsx).
  const asked = useShownNote();
  const resuming = useRef<string>(undefined);
  useEffect(() => {
    if (layers !== undefined && asked !== undefined && unbornNote(asked.noteId)) {
      resuming.current = asked.noteId;
    }
  }, [asked]);
  useEffect(() => {
    const noteId = resuming.current;
    if (noteId !== undefined && state.shown) {
      resuming.current = undefined;
      if (!making || draft !== noteId) {
        resume(noteId);
      }
    }
  }, [asked, state.shown]);

  // A step of a note being made that shows none, as after a reload, shows the tab's layer at its
  // address instead.
  useEffect(() => {
    if (making && draft === undefined) {
      replaceAddress(hashNow());
    }
  }, [making, draft === undefined]);

  // Shows a note being made again, a step of its own as ＋ took one.
  function resume(noteId: string) {
    drafted.current = { noteId, stepped: true };
    setDraft(noteId);
    if (!making) {
      stepInto("note");
    }
  }

  function startNew() {
    if (layers !== undefined) {
      if (making && draft !== undefined && blankAndUnborn(draft)) {
        return;
      }
      if (draft !== undefined && blankAndUnborn(draft)) {
        forget(draft);
      }
      const noteId = startWriting();
      drafted.current = { noteId, stepped: true };
      setDraft(noteId);
      setMade(noteId);
      stepInto("note");
      return;
    }
    if (draft !== undefined && blankAndUnborn(draft)) {
      return;
    }
    const noteId = startWriting();
    const stepped = state.open !== undefined;
    drafted.current = { noteId, stepped };
    setDraft(noteId);
    setMade(noteId);
    if (stepped) {
      moveSpace(notesListAddress(state.scope), "push");
    }
  }

  // Jump ②: the reading space at the passage, the note beside it in the 笔记 tab.
  function turn(opening: Opening) {
    if (shownId === undefined) {
      location.hash = opening.link;
      return;
    }
    turnToReading(
      { noteId: shownId, itemId: opening.itemId, anchors: opening.anchors },
      opening.link,
    );
  }

  function pressTab(name: Tab) {
    if (sheet.stands) {
      if (sheet.height === "collapsed") {
        sheet.to("half");
      } else if (name === tab) {
        sheet.to("collapsed");
      }
    }
    setTab(name);
  }

  // A passage pressed in the sheet's 引用的来源 brings the sheet down to half height from full, and
  // its citation in the note into view above the sheet, where it glows as a passage pressed glows
  // in the reader.
  useLayoutEffect(() => {
    const passageId = pressed.passageId;
    if (pressed.from !== "sources" || passageId === undefined || !sheet.stands) {
      return;
    }
    const citation = document.querySelector(
      `.notes-middle [data-passage="${CSS.escape(passageId)}"]`,
    );
    if (citation !== null) {
      bringIntoRoom(citation);
      const range = document.createRange();
      range.selectNodeContents(citation);
      glowOver([range]);
    }
  }, [pressed]);

  async function remove() {
    if (shown === undefined) {
      return;
    }
    if (currentId(shown) === shown && shown === draft) {
      forget(shown);
      setDraft(undefined);
      drafted.current = undefined;
      return;
    }
    await dropNote(currentId(shown));
    moveSpace(notesListAddress(state.scope), "replace");
  }

  const entry =
    notes.state === "ready" ? notes.value.find((one) => one.id === shownId) : undefined;
  // Whether the note is pinned: as the list says, or, where the list does not hold it, as the
  // service said as the note was read; not known while the notes are read.
  const pinned =
    notes.state !== "ready"
      ? undefined
      : entry !== undefined
        ? entry.pinned !== null
        : session?.state === "ready"
          ? session.note.pinned !== null
          : undefined;
  const text = session?.state === "ready" ? textOf(session) : undefined;
  const name = text === undefined ? say(UNTITLED) : noteName(text.title, text.markdown, say);
  const born = shown !== undefined && currentId(shown) !== draft;
  const put: PutDown | undefined =
    shown !== undefined && held ? (excerpt) => putAtCursor(shown, excerpt) : undefined;
  const place: EditorPlace = {
    kind: "space",
    pressed: pressedNow,
    onPress: (passageId) => {
      setPressed({ opening: openings, passageId, from: "note" });
      setTab("sources");
      if (sheet.stands && sheet.height !== "half") {
        sheet.to("half");
      }
    },
    back: layers === undefined ? null : <LayerBack to="list" />,
    controls: (
      <>
        <PinPress noteId={born ? shownId : undefined} pinned={pinned} />
        <NoteMenu name={name} onDelete={remove} />
      </>
    ),
    open: (noteId) => moveSpace({ page: "notes", place: { kind: "note", noteId } }, "push"),
  };

  return (
    <div className="notes-space" data-open={shown !== undefined}>
      {layers !== undefined && (
        <LayerInSight layer={1}>
          <PhoneHome page="notes" adding={{ name: NEW_NOTE, add: startNew }}>
            <NotesNav state={state} folders={folders} entries={entries} />
          </PhoneHome>
        </LayerInSight>
      )}
      <LayerInSight layer={2}>
        <NotesList
          state={state}
          scopeTitle={scopeTitle}
          entries={entries}
          folderOf={folderOf}
          draft={draft}
          made={made}
          shownId={shownId}
          onNew={startNew}
          onDraft={
            layers !== undefined && !making && draft !== undefined
              ? () => resume(draft)
              : undefined
          }
        />
      </LayerInSight>
      <LayerInSight layer={3}>
        <div className="notes-middle">
          {shown === undefined ? (
            <p className="status notes-nothing">{say(NOTHING_OPEN)}</p>
          ) : !held ? (
            <p className="status notes-nothing">{say(WRITTEN_BESIDE)}</p>
          ) : (
            <EditorBoundary
              key={openings}
              failed={(why) => (
                <>
                  {layers !== undefined && <div className="note-head">{place.back}</div>}
                  <p className="status failed notes-nothing">{why}</p>
                </>
              )}
              onFailed={() => setFailedOpening(openings)}
            >
              <Suspense fallback={<p className="status notes-nothing">{say(LOADING_EDITOR)}</p>}>
                <NoteEditor noteId={shown} place={place} />
              </Suspense>
            </EditorBoundary>
          )}
        </div>
        <aside
          ref={sheet.own}
          className="notes-beside"
          aria-label={say(BESIDE)}
          data-sheet={sheet.stands ? sheet.height : undefined}
        >
          {shown === undefined ? (
            <p className="status notes-beside-nothing">{say(NOTHING_BESIDE)}</p>
          ) : (
            <>
              {sheet.stands && <SheetHandle sheet={sheet} />}
              <TabRow
                className="notes-tabs seg sheet-bar"
                tabs={(Object.keys(TAB_NAMES) as Tab[]).map((name) => ({
                  name,
                  tabId: `notes-tab-${name}`,
                  panelId: `notes-panel-${name}`,
                  label: (
                    <>
                      {say(TAB_NAMES[name])}
                      {name === "sources" && items !== undefined && items.length > 0 && (
                        <small>{items.length}</small>
                      )}
                    </>
                  ),
                }))}
                chosen={tab}
                onChoose={setTab}
                onPress={pressTab}
                expanded={sheet.stands ? sheet.height !== "collapsed" : undefined}
              />
              <div
                id="notes-panel-sources"
                role="tabpanel"
                aria-labelledby="notes-tab-sources"
                className="notes-panel"
                hidden={tab !== "sources"}
              >
                {session?.state === "failed" ? (
                  <p className="status failed">{session.reason}</p>
                ) : items === undefined && editorFailed ? (
                  <p className="status failed">{say(NOTE_UNOPENED)}</p>
                ) : items === undefined ? (
                  <p className="status">{say(READING_NOTE)}</p>
                ) : (
                  <CitedSources
                    items={items}
                    entries={entries.loaded.state === "ready" ? entries.loaded.value : undefined}
                    pressed={pressedNow}
                    onPress={(passageId) => {
                      sheet.lower();
                      setPressed({ opening: openings, passageId, from: "sources" });
                    }}
                    onOpen={turn}
                  />
                )}
              </div>
              <div
                id="notes-panel-highlights"
                role="tabpanel"
                aria-labelledby="notes-tab-highlights"
                className="notes-panel"
                hidden={tab !== "highlights"}
              >
                <SpaceHighlights
                  chosen={tab === "highlights"}
                  shown={state.shown && tab === "highlights"}
                  onTurn={(itemId, anchors, link) => turn({ itemId, anchors, link })}
                  put={put}
                />
              </div>
            </>
          )}
        </aside>
      </LayerInSight>
    </div>
  );
}
