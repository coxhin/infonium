import type { Folder, ItemEntry } from "./client";
import { noteLink, type NotesScope } from "./links";
import type { Watched } from "./loading";
import { byName } from "./nameorder";
import { useNotes } from "./notelist";
import type { NotesState } from "./spaces";
import { useWords, type Say, type Words } from "./words";
import "./notesspace.css";

// The notes space, as the shell leaves it to be built: its scopes in the sidebar, and right of the
// sidebar the scope selected, the notes as links, and the note the address opens. It stands in
// until the notes space is built, and proves the shell's addresses, places and switch.

const SCOPE_NAMES: Record<Exclude<NotesScope["kind"], "folder">, Words> = {
  all: { zh: "全部笔记", en: "All notes" },
  pinned: { zh: "置顶", en: "Pinned" },
  recent: { zh: "最近", en: "Recent" },
  unfiled: { zh: "未分类", en: "Unfiled" },
  uncited: { zh: "没有引用", en: "Citing nothing" },
};
const BY_FOLDER: Words = { zh: "按引用的分类", en: "By the folders cited" };
const FOLDER: Words = { zh: "分类", en: "Folder" };
const NOTES_SCOPES: Words = { zh: "笔记的范围", en: "Scopes of notes" };
const STAND_IN: Words = {
  zh: "笔记空间还在搭建。下面是文库里的全部笔记，还没有按范围筛选。",
  en: "The notes space is still being built. Below are all the notes of the library, not yet narrowed to the scope.",
};
const OPEN_NOTE: Words<(noteId: string) => string> = {
  zh: (noteId) => `打开的笔记：${noteId}`,
  en: (noteId) => `Open note: ${noteId}`,
};
const NOTHING_OPEN: Words = { zh: "没有打开的笔记。", en: "No note is open." };
const UNTITLED: Words = { zh: "无标题", en: "Untitled" };
const NO_NOTES: Words = { zh: "还没有笔记。", en: "There are no notes yet." };
const NOTES_UNREAD: Words = { zh: "笔记没有读到：", en: "The notes could not be read: " };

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

function scopeName(scope: NotesScope, folders: Folder[], say: Say): string {
  return scope.kind === "folder"
    ? (folders.find((folder) => folder.id === scope.folderId)?.name ?? say(FOLDER))
    : say(SCOPE_NAMES[scope.kind]);
}

// One scope, as a row that selects it, marked while it is selected.
function ScopeRow({
  scope,
  name,
  state,
}: {
  scope: NotesScope;
  name: string;
  state: NotesState;
}) {
  return (
    <li>
      <button
        className="notes-scope"
        aria-current={sameScope(scope, state.scope) ? "true" : undefined}
        onClick={() => state.select(scope)}
      >
        {name}
      </button>
    </li>
  );
}

// The notes space's part of the sidebar: its scopes, each folder among them.
export function NotesNav({
  state,
  folders,
}: {
  // The space's place and how its scope is chosen.
  state: NotesState;
  // The library's folders, read once above the spaces.
  folders: Watched<Folder[]>;
}) {
  const say = useWords();
  const named = foldersOf(folders);
  return (
    <div className="notes-nav" role="group" aria-label={say(NOTES_SCOPES)}>
      <ul>
        {(["all", "pinned", "recent"] as const).map((kind) => (
          <ScopeRow key={kind} scope={{ kind }} name={say(SCOPE_NAMES[kind])} state={state} />
        ))}
      </ul>
      <h2>{say(BY_FOLDER)}</h2>
      <ul>
        {named.map((folder) => (
          <ScopeRow
            key={folder.id}
            scope={{ kind: "folder", folderId: folder.id }}
            name={folder.name}
            state={state}
          />
        ))}
        {(["unfiled", "uncited"] as const).map((kind) => (
          <ScopeRow key={kind} scope={{ kind }} name={say(SCOPE_NAMES[kind])} state={state} />
        ))}
      </ul>
    </div>
  );
}

// Everything of the notes space right of the sidebar: the scope selected, the library's notes as
// links that open them, and the note the address opens.
export function NotesSpace({
  state,
  folders,
}: {
  // The space's place and how its scope is chosen.
  state: NotesState;
  // The library's folders, read once above the spaces.
  folders: Watched<Folder[]>;
  // The library's items, whose folders tell which folders a note's cited items are in.
  entries: Watched<ItemEntry[]>;
}) {
  const say = useWords();
  const notes = useNotes();
  return (
    <section className="notes-space">
      <h2>{scopeName(state.scope, foldersOf(folders), say)}</h2>
      <p className="status">{say(STAND_IN)}</p>
      <p>{state.open === undefined ? say(NOTHING_OPEN) : say(OPEN_NOTE)(state.open)}</p>
      {notes.state === "failed" && (
        <p className="status failed">
          {say(NOTES_UNREAD)}
          {notes.reason}
        </p>
      )}
      {notes.state === "ready" &&
        (notes.value.length === 0 ? (
          <p className="status">{say(NO_NOTES)}</p>
        ) : (
          <ul>
            {notes.value.map((note) => (
              <li key={note.id}>
                <a
                  href={noteLink(note.id)}
                  aria-current={note.id === state.open ? "page" : undefined}
                >
                  {note.title.trim() || say(UNTITLED)}
                </a>
              </li>
            ))}
          </ul>
        ))}
    </section>
  );
}
