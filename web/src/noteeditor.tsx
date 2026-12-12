import { Selection } from "@tiptap/pm/state";
import { EditorContent, useEditor, useEditorState, type Editor } from "@tiptap/react";
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
  type Ref,
} from "react";
import type { Opener } from "./chat";
import type { Citing } from "./citing";
import { CANCEL, RETRY, SAVING } from "./commonwords";
import { useFoundWordsMarked } from "./foundwords";
import {
  addLinked,
  attachWriter,
  failureText,
  freshen,
  handIn,
  keepAgain,
  keepAsNew,
  letGo,
  linkedPassage,
  newPassageId,
  OVERTAKEN,
  passagesOf,
  putInPlace,
  REMOVED,
  refusedWords,
  takePlaceInText,
  textOf,
  TITLE_CHARACTERS,
  useOpening,
  useSession,
  type Keeping,
  type Linked,
  type PlaceInText,
  type Ready,
  type Text,
  type Writer,
} from "./notekeeping";
import { openNote, takeJustMade } from "./notelist";
import { isWebAddress } from "./notemarkdown";
import {
  chipAt,
  linkedIds,
  markdownOf,
  noteExtensions,
  showChips,
  unheld,
  type ChipLook,
  type Hands,
} from "./noteschema";
import { NoteTools } from "./notetools";
import type { Seat } from "./seat";
import { ENGLISH_LIST, useWords, type Say, type Words } from "./words";
import "./noteeditor.css";

// The editor a note is written in. It is fetched when a note is first opened, so that the
// reader's first load does not carry it.

// Where the editor stands, and what a press of a citation in it does there. Beside the reader it
// shows the passage in the reader, opening its item where another is on show, and a citation is
// pressed while the reader shows its passage. In the notes space the passage is shown beside the
// note first, and the citation shown there is the one pressed; the space gives what stands in
// the head beside where the note is: the way back to the list, where there is one, and the
// presses that act on the note.
export type EditorPlace =
  | { kind: "side"; seat: Seat | undefined; citing: Citing; onOpen: Opener }
  | {
      kind: "space";
      pressed: string | undefined;
      onPress: (passageId: string) => void;
      back: ReactNode;
      controls: ReactNode;
      // Opens another note in the space, as one the text was kept apart in.
      open: (noteId: string) => void;
    };

type Shown = { noteId: string; place: EditorPlace };

// How long after the last key a change is kept.
const MOMENT_MS = 800;
// Safari can end composition just before the Enter that confirms the word.
const COMPOSING_KEY_CODE = 229;
const NO_WEB_ADDRESS: Words = {
  zh: "链接只能指向其他网站的 http 或 https 网址。",
  en: "A link can lead only to an http or https address of another site.",
};

// What the editor's element is, for the editor to be told it at its making and again when the
// language changes: the editor takes its props anew only when they are another object, so each
// language has its own, made once.
function editorProps(label: string, keys: string) {
  return {
    attributes: {
      class: "note-text",
      role: "textbox",
      "aria-multiline": "true",
      "aria-label": label,
      "aria-description": keys,
    },
  };
}

const EDITOR_PROPS: Words<ReturnType<typeof editorProps>> = {
  zh: editorProps("笔记正文", "Esc 回到格式按钮；Alt+Enter 打开光标处的引文或链接"),
  en: editorProps(
    "Note text",
    "Esc goes back to the formatting buttons; Alt+Enter opens the citation or link at the cursor",
  ),
};
const ATTRIBUTION: Words<(title: string) => string> = {
  zh: (title) => `——${title}`,
  en: (title) => `— ${title}`,
};
const MOVED_SINCE: Words = {
  zh: "原文后来略有改动，现在的字句与链接时略有不同。",
  en: "The source changed a little later, and its words now differ slightly from those linked.",
};
const LOST_SINCE: Words<(revision: number) => string> = {
  zh: (revision) => `这一篇重新读取后找不到这段了，按下打开链接时的第 ${revision} 版。`,
  en: (revision) =>
    `This passage was not found when the item was read again. Pressing it opens Revision ${revision}, which it was linked in.`,
};
const REVISION: Words<(revision: number) => string> = {
  zh: (revision) => `第 ${revision} 版`,
  en: (revision) => `Revision ${revision}`,
};
// Of a passage whose item was deleted for good: the note keeps its words, and the chip leads
// nowhere.
const SOURCE_DELETED: Words = { zh: "来源已删除", en: "source deleted" };
const DELETED_SINCE: Words = {
  zh: "这段引文所在的一篇已永久删除，打不开了。",
  en: "The item this passage was in has been deleted for good, so it cannot be opened.",
};
const DELETED_LOOK: Words<ChipLook> = {
  zh: { title: DELETED_SINCE.zh, standing: "deleted", revision: SOURCE_DELETED.zh, pressed: false },
  en: { title: DELETED_SINCE.en, standing: "deleted", revision: SOURCE_DELETED.en, pressed: false },
};

function chipTitle(linked: Linked, say: Say): string {
  const lines = [
    linked.passage.anchors.map((anchor) => anchor.quote).join(" … "),
    say(ATTRIBUTION)(linked.title),
  ];
  const { whereabouts } = linked;
  if (whereabouts.kind === "found" && !whereabouts.exact) {
    lines.push(say(MOVED_SINCE));
  }
  if (whereabouts.kind === "lost") {
    lines.push(say(LOST_SINCE)(whereabouts.revision));
  }
  return lines.join("\n");
}

function isPressed(passageId: string, linked: Linked, place: EditorPlace): boolean {
  const { whereabouts } = linked;
  return place.kind === "space"
    ? place.pressed === passageId
    : whereabouts.kind === "found" && place.citing.isPressed(whereabouts.anchors[0]);
}

function lookOf(passageId: string, linked: Linked, place: EditorPlace, say: Say): ChipLook {
  const { whereabouts } = linked;
  return {
    title: chipTitle(linked, say),
    standing: whereabouts.kind === "lost" ? "lost" : whereabouts.exact ? "found" : "moved",
    revision: whereabouts.kind === "lost" ? say(REVISION)(whereabouts.revision) : undefined,
    pressed: isPressed(passageId, linked, place),
  };
}

// What scrolls the text: the nearest pane around it that scrolls, or the window.
function scrollerOf(element: HTMLElement): HTMLElement {
  for (let around = element.parentElement; around !== null; around = around.parentElement) {
    const { overflowY } = getComputedStyle(around);
    const scrolls = overflowY === "auto" || overflowY === "scroll";
    if (scrolls && around.scrollHeight > around.clientHeight) {
      return around;
    }
  }
  return document.documentElement;
}

// Where the text begins to be seen, from the top of the window: under the top of what scrolls it
// and under the head and controls that stand over the text as it scrolls.
function shownTop(editorRoot: HTMLElement, scroller: HTMLElement): number {
  const scrollerTop =
    scroller === document.documentElement ? 0 : scroller.getBoundingClientRect().top;
  const over = [...editorRoot.querySelectorAll<HTMLElement>(STANDS_OVER)].map(
    (part) => part.getBoundingClientRect().bottom,
  );
  return Math.max(scrollerTop, ...over);
}

function openAddress(address: string): void {
  if (isWebAddress(address)) {
    window.open(address, "_blank", "noopener,noreferrer");
  }
}

// A passage carried on the clipboard, which may come from any page: what is not a passage of
// a note as this app writes it is not taken as one.
function carriedLinked(carried: string): Linked | undefined {
  let value: unknown;
  try {
    value = JSON.parse(carried);
  } catch {
    // Not JSON: the chip is pasted as words that link to nothing.
    return undefined;
  }
  const linked = value as Partial<Linked> | null;
  return typeof linked?.itemId === "string" &&
    typeof linked.title === "string" &&
    Array.isArray(linked.passage?.anchors) &&
    linked.passage.anchors.length > 0 &&
    (linked.whereabouts?.kind === "found" || linked.whereabouts?.kind === "lost")
    ? (linked as Linked)
    : undefined;
}

// Where the note's text stands, said to a screen reader as it changes; what was written and
// not sent is offered a way on.
// The ways on for a text not sent, of which one at a time is under way.
type Offers = {
  putInPlace: () => void;
  keepAsNew: () => void;
  letGo: () => void;
  offering: boolean;
  problem: string | undefined;
};

const NOT_DONE: Words = { zh: "没有做到：", en: "Not done: " };
const NOT_SAVED: Words = { zh: "没有保存：", en: "Not saved: " };
const SAVED_ON_RETURN: Words = {
  zh: "，服务回来后会自动保存",
  en: ". It will be saved once the service is back.",
};
const ALL_STILL_HERE: Words<(why: string) => string> = {
  zh: (why) => `${why}写下的内容都还在这里。`,
  en: (why) => `${why} Everything written is still here.`,
};
const PUT_IN_PLACE: Words = {
  zh: "用这里的替换那边的",
  en: "Replace the other version with this one",
};
const KEEP_AS_NEW: Words = { zh: "另存为新笔记", en: "Save as a new note" };
const LET_GO: Words = {
  zh: "放弃这里的，读入那边的",
  en: "Discard this version and load the other",
};
const SAVED: Words = { zh: "已保存", en: "Saved" };
const BACK_TO_LIST: Words = { zh: "回到笔记列表", en: "Back to the list of notes" };
const NOTE_LIST: Words = { zh: "笔记列表", en: "Notes" };
// Where a note open in the notes space is: among the notes, under its title.
const NOTES: Words = { zh: "笔记", en: "Notes" };
const UNTITLED_NOTE: Words = { zh: "无题笔记", en: "Untitled note" };
// The parts of an editor that stand over its text as the text scrolls under them.
const STANDS_OVER = ":scope > header, :scope > .note-head, .note-page > .note-controls";
// A pointer that is a finger, where a text taking the keyboard brings up the screen's keyboard.
const COARSE = "(pointer: coarse)";

// Whether nothing holds the keyboard: nothing at all, or what pressed the way here, in a space
// gone from sight, which the browser takes the keyboard from once it draws the page again.
function keyboardFree(): boolean {
  const held = document.activeElement;
  return held === null || held === document.body || held.closest("[inert]") !== null;
}

function KeepingNote({
  noteId,
  keeping,
  typing,
  offers,
}: {
  noteId: string;
  keeping: Keeping;
  typing: boolean;
  offers: Offers;
}) {
  const say = useWords();
  const said =
    offers.problem === undefined ? null : (
      <p>
        {say(NOT_DONE)}
        {offers.problem}
      </p>
    );
  switch (keeping.state) {
    case "unkept":
      return (
        <p className="keeping failed" role="alert">
          {say(NOT_SAVED)}
          {keeping.reason}
          {keeping.away && say(SAVED_ON_RETURN)}
          <button onClick={() => keepAgain(noteId)}>{say(RETRY)}</button>
        </p>
      );
    case "overtaken":
      return (
        <div className="keeping failed" role="alert" aria-busy={offers.offering}>
          <p>{say(ALL_STILL_HERE)(say(OVERTAKEN))}</p>
          <button disabled={offers.offering} onClick={offers.putInPlace}>
            {say(PUT_IN_PLACE)}
          </button>
          <button disabled={offers.offering} onClick={offers.keepAsNew}>
            {say(KEEP_AS_NEW)}
          </button>
          <button disabled={offers.offering} onClick={offers.letGo}>
            {say(LET_GO)}
          </button>
          {said}
        </div>
      );
    case "removed":
      return (
        <div className="keeping failed" role="alert" aria-busy={offers.offering}>
          <p>{say(ALL_STILL_HERE)(say(REMOVED))}</p>
          <button disabled={offers.offering} onClick={offers.keepAsNew}>
            {say(KEEP_AS_NEW)}
          </button>
          {said}
        </div>
      );
    case "kept":
    case "keeping":
      return (
        <p className="keeping" role="status">
          {typing || keeping.state === "keeping" ? say(SAVING) : say(SAVED)}
        </p>
      );
  }
}

function Back({ ref }: { ref?: Ref<HTMLButtonElement> }) {
  const say = useWords();
  return (
    <button
      ref={ref}
      className="back quiet"
      aria-label={say(BACK_TO_LIST)}
      onClick={() => openNote(undefined)}
    >
      ←<span className="back-words"> {say(NOTE_LIST)}</span>
    </button>
  );
}

const REFUSED_PASSAGES: Words<(quotes: string[]) => string> = {
  zh: (quotes) =>
    `服务没有收下引文${quotes.map((quote) => `「${quote}」`).join("、")}，它在笔记里只剩文字，可以找到后删去。`,
  en: (quotes) => {
    const named = ENGLISH_LIST.format(quotes.map((quote) => `“${quote}”`));
    return quotes.length === 1
      ? `The service did not take the citation ${named}. It is only words in the note now; you can find it and delete it.`
      : `The service did not take the citations ${named}. They are only words in the note now; you can find them and delete them.`;
  },
};
const LINK_ADDRESS: Words = { zh: "链接的网址", en: "Address of the link" };
const CONFIRM: Words = { zh: "确定", en: "OK" };
const UNLINK: Words = { zh: "去掉链接", en: "Remove link" };
const UNHELD: Words<(kinds: string[]) => string> = {
  zh: (kinds) =>
    `这篇笔记的 Markdown 里有编辑器不能显示的${kinds.join("、")}；编辑后它们会变成纯文字或丢失。`,
  en: (kinds) =>
    `This note's Markdown holds ${ENGLISH_LIST.format(kinds)}, which the editor cannot show; an edit turns them into plain text or drops them.`,
};
const TITLE: Words = { zh: "标题", en: "Title" };
const CITATION_HERE: Words = { zh: "引文：", en: "Citation: " };
const SHOW_PASSAGE: Words = { zh: "显示这段原文", en: "Show the passage" };
const LINK_HERE: Words = { zh: "链接：", en: "Link: " };
const OPEN_IN_TAB: Words = { zh: "在新标签页打开", en: "Open in a new tab" };
const CHANGE_LINK: Words = { zh: "修改", en: "Edit" };
const OPENING_NOTE: Words = { zh: "正在打开笔记…", en: "Opening the note…" };

// Where the reader is in the text, as an editor of the note in another place goes on from it: the
// selection, and whether the reader put it in the text, and the place in the text at the top of
// what is in view, none where the text is in view from its start, or not in view.
function placeOf(editor: Editor, editorRoot: HTMLElement | null, put: boolean): PlaceInText {
  const { anchor, head } = editor.state.selection;
  const text = editor.view.dom;
  if (editorRoot === null || !text.isConnected) {
    return { anchor, head, put, top: undefined };
  }
  const box = text.getBoundingClientRect();
  const top = shownTop(editorRoot, scrollerOf(text));
  const at =
    box.top < top && top < box.bottom
      ? editor.view.posAtCoords({ left: box.left + box.width / 2, top: top + 1 })
      : null;
  return { anchor, head, put, top: at?.pos };
}

// A note opened anew starts at its top: the pane that scrolls the editor is scrolled to its top,
// whatever it was scrolled to for what it showed before. The window is left as it is. The pane is
// found from the editor's own element, which is on the page as the editor is drawn, while the text
// may not be yet: TipTap makes the text anew where React drew the editor a while before putting it
// on the page.
function startAtTop(editorRoot: HTMLElement | null): void {
  const scroller = editorRoot === null ? document.documentElement : scrollerOf(editorRoot);
  if (scroller !== document.documentElement) {
    scroller.scrollTop = 0;
  }
}

// Goes on from where the reader was in the text in another editor of the note: the selection, where
// the reader put it in the text, and the text scrolled so that the place at the top of the view is
// there again, or at its top where the text was not in view there.
function goOnFrom(editor: Editor, editorRoot: HTMLElement | null, place: PlaceInText): void {
  const size = editor.state.doc.content.size;
  const within = (position: number) => Math.max(0, Math.min(position, size));
  if (place.put) {
    editor.commands.setTextSelection({ from: within(place.anchor), to: within(place.head) });
  }
  if (place.top === undefined || editorRoot === null) {
    startAtTop(editorRoot);
    return;
  }
  const scroller = scrollerOf(editor.view.dom);
  const away = editor.view.coordsAtPos(within(place.top)).top - shownTop(editorRoot, scroller);
  if (scroller === document.documentElement) {
    scrollBy({ top: away, behavior: "instant" });
  } else {
    scroller.scrollTop += away;
  }
}

// The editor of one reading of the note; the first reading drawn for an opening of the note is of
// the note opened anew.
function Writing({ noteId, place, ready, anew }: Shown & { ready: Ready; anew: boolean }) {
  const say = useWords();
  const start = textOf(ready);
  const [title, setTitle] = useState(start.title);
  const [typing, setTyping] = useState(false);
  const [offering, setOffering] = useState(false);
  const [offerProblem, setOfferProblem] = useState<string>();
  const refusals = refusedWords(ready);
  // The address being given to a link, and why it was refused.
  const [linking, setLinking] = useState<{ address: string; refused: boolean }>();
  const written = useRef({ title: start.title, dirty: false, composingTitle: false });
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const toolbar = useRef<HTMLDivElement>(null);
  const addressField = useRef<HTMLInputElement>(null);
  const titleField = useRef<HTMLInputElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  const root = useRef<HTMLDivElement>(null);
  // Whether the reader has put the cursor in the text, where an excerpt put at the cursor goes;
  // until then it goes at the end.
  const cursorPut = useRef(false);
  // Where the reader was in the editor of the note in the other place, as this one took it from
  // that one: taken once, and held for this editor.
  const handed = useRef<PlaceInText>(undefined);
  const near = useRef(place);
  useLayoutEffect(() => {
    near.current = place;
  });

  // What the editor asks of the note, and what the note asks of the editor, reach both as they
  // are at the latest render: React may make the editor anew, as it does while it checks a
  // component twice in development, and a closure of an earlier render holds the editor gone.
  const acts = useRef<Hands | undefined>(undefined);
  const writing = useRef<Writer | undefined>(undefined);
  const hands = useMemo<Hands>(
    () => ({
      press: (passageId) => acts.current?.press(passageId),
      openHere: () => acts.current?.openHere() ?? false,
      leave: () => acts.current?.leave(),
      askLink: () => acts.current?.askLink(),
      carry: (passageId) => acts.current?.carry(passageId),
      adopt: (passageId, carried) => acts.current?.adopt(passageId, carried) ?? passageId,
    }),
    [],
  );
  // The options are the same at every render, so that the editor is not set up again.
  const extensions = useMemo(() => noteExtensions(hands), []);
  const editor = useEditor({
    extensions,
    content: start.markdown,
    contentType: "markdown",
    immediatelyRender: true,
    shouldRerenderOnTransaction: false,
    editorProps: say(EDITOR_PROPS),
    onUpdate: () => changed(),
    onFocus: () => {
      cursorPut.current = true;
    },
    onBlur: () => handInTyped(false),
  });
  useFoundWordsMarked(noteId, place.kind === "space", editor);

  // A note just made is to be written in, so its title takes the keyboard. Beside the reader, a
  // note opened from a control that has gone with the list gives the keyboard to the way back,
  // which brings up no screen keyboard. An editor that goes on from where the reader was in another
  // place's, with the cursor the reader put in the text, is there in the text, and takes the
  // keyboard there where nothing else holds it and no screen keyboard would come up.
  useLayoutEffect(() => {
    handed.current ??= takePlaceInText(noteId);
    const goneOn = handed.current;
    if (goneOn !== undefined) {
      goOnFrom(editor, root.current, goneOn);
      cursorPut.current = goneOn.put;
    } else if (anew) {
      startAtTop(root.current);
    }
    if (takeJustMade(noteId)) {
      titleField.current?.focus();
    } else if (keyboardFree()) {
      if (goneOn?.put === true && !matchMedia(COARSE).matches) {
        editor.view.focus();
      } else if (place.kind === "side") {
        back.current?.focus();
      }
    }
  }, []);

  function text(): Text {
    return {
      title: written.current.title,
      markdown: markdownOf(editor),
      passages: passagesOf(noteId, linkedIds(editor.state.doc)),
    };
  }

  function composing(): boolean {
    return written.current.composingTitle || editor.view.composing;
  }

  // What was typed is handed in, unless a word is still being composed by an input method,
  // which is handed in once it is written; as the page is left it is handed in as it stands.
  // Answers whether what was typed is still not handed in.
  function handInTyped(leaving: boolean): boolean {
    clearTimeout(timer.current);
    if (!written.current.dirty) {
      return false;
    }
    if (!leaving && composing()) {
      timer.current = setTimeout(() => writing.current?.flush(false), MOMENT_MS);
      return true;
    }
    written.current.dirty = false;
    setTyping(false);
    handIn(noteId, text(), leaving, false, ready.reading);
    return false;
  }

  function changed() {
    written.current.dirty = true;
    setTyping(true);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => writing.current?.flush(false), MOMENT_MS);
  }

  function press(passageId: string) {
    const linked = linkedPassage(noteId, passageId);
    if (linked === undefined) {
      return;
    }
    const { whereabouts, itemId } = linked;
    const at = near.current;
    if (at.kind === "space") {
      at.onPress(passageId);
      return;
    }
    const { seat: seated, citing: pointing, onOpen: opening } = at;
    if (whereabouts.kind === "lost") {
      pointing.openInRevision(whereabouts.anchors, itemId, whereabouts.revision);
    } else if (seated?.itemId === itemId) {
      pointing.point(whereabouts.anchors);
    } else {
      opening(itemId, whereabouts.anchors);
    }
  }

  // A pasted chip goes under the id this note holds its very passage by; one this note does
  // not hold is taken with its passage under a new id; one that carries no passage links to
  // nothing unless this note holds its id.
  function adoptPasted(passageId: string, carried: string | undefined): string {
    const held = linkedPassage(noteId, passageId);
    const linked = carried === undefined ? undefined : carriedLinked(carried);
    const taken = (id: string) => linkedPassage(noteId, id) !== undefined;
    if (linked === undefined) {
      return held !== undefined && carried === undefined ? passageId : newPassageId(taken);
    }
    const same = JSON.stringify(linked.passage);
    if (held !== undefined && JSON.stringify(held.passage) === same) {
      return passageId;
    }
    const fresh = newPassageId(taken);
    addLinked(noteId, new Map([[fresh, linked]]));
    return fresh;
  }

  acts.current = {
    press,
    openHere() {
      const passageId = chipAt(editor.state);
      if (passageId !== undefined) {
        press(passageId);
        return true;
      }
      if (editor.isActive("link")) {
        openAddress(String(editor.getAttributes("link").href ?? ""));
        return true;
      }
      return false;
    },
    leave() {
      toolbar.current?.querySelector<HTMLButtonElement>('button[tabindex="0"]')?.focus();
    },
    askLink() {
      setLinking({ address: String(editor.getAttributes("link").href ?? ""), refused: false });
    },
    carry(passageId) {
      const linked = linkedPassage(noteId, passageId);
      return linked === undefined ? undefined : JSON.stringify(linked);
    },
    adopt: adoptPasted,
  };

  function append(markdown: string) {
    // The excerpt takes the place of the empty paragraphs at the end, which the editor keeps
    // there for the cursor and which are not the note's.
    const { doc } = editor.state;
    const end = doc.content.size;
    let from = end;
    for (let index = doc.childCount - 1; index >= 0; index -= 1) {
      const block = doc.child(index);
      if (block.type.name !== "paragraph" || block.content.size > 0) {
        break;
      }
      from -= block.nodeSize;
    }
    editor.commands.insertContentAt(from === end ? end : { from, to: end }, markdown, {
      contentType: "markdown",
      updateSelection: false,
    });
    changed();
  }

  writing.current = {
    text,
    typing: () => written.current.dirty || composing(),
    append,
    // Where the cursor is, after what is selected, and the cursor after it, so that the next one
    // follows it; at the end while the reader has not put the cursor in the text. It is brought
    // into view.
    insert(markdown) {
      if (!cursorPut.current) {
        append(markdown);
        return;
      }
      const { to } = editor.state.selection;
      editor
        .chain()
        .insertContentAt(to, markdown, { contentType: "markdown" })
        .scrollIntoView()
        .run();
      changed();
    },
    flush: handInTyped,
    place: () => placeOf(editor, root.current, cursorPut.current),
  };

  useEffect(
    () =>
      attachWriter(noteId, {
        text: () => writing.current?.text() ?? start,
        typing: () => writing.current?.typing() ?? false,
        append: (markdown) => writing.current?.append(markdown),
        insert: (markdown) => writing.current?.insert(markdown),
        flush: (leaving) => writing.current?.flush(leaving) ?? false,
        place: () => writing.current?.place() ?? { anchor: 0, head: 0, put: false, top: undefined },
      }),
    [],
  );
  // What was typed is handed in when the note is left, and when another item comes on show.
  const seatedItem = place.kind === "side" ? place.seat?.itemId : undefined;
  useEffect(() => () => void writing.current?.flush(false), [seatedItem]);
  useEffect(() => {
    if (linking !== undefined) {
      addressField.current?.focus();
    }
  }, [linking === undefined]);

  const looks = new Map([
    ...ready.note.deleted.map((passageId) => [passageId, say(DELETED_LOOK)] as const),
    ...[...ready.linked]
      .filter(([passageId]) => !ready.refused.has(passageId))
      .map(([passageId, linked]) => [passageId, lookOf(passageId, linked, place, say)] as const),
  ]);
  const lookKey = JSON.stringify([...looks]);
  useEffect(() => showChips(editor, looks), [lookKey, editor]);

  const here = useEditorState({
    editor,
    selector: ({ editor: shown }) => ({
      chip: chipAt(shown.state),
      address: shown.isActive("link") ? String(shown.getAttributes("link").href ?? "") : undefined,
    }),
  });

  function retitle(words: string) {
    setTitle(words);
    // Show the input method's unfinished word, but even a save on leaving the page should
    // only take the title as last confirmed.
    if (!written.current.composingTitle) {
      written.current.title = words;
    }
    changed();
  }

  // What is written here, overtaken or of a removed note, is kept as a new note, opened.
  // One way on at a time; while it is under way nothing can be typed, so that what the reader
  // sees is what it takes.
  async function offer(doing: () => Promise<unknown>) {
    setOffering(true);
    setOfferProblem(undefined);
    editor.setEditable(false, false);
    try {
      await doing();
    } catch (error) {
      setOfferProblem(failureText(error));
    } finally {
      if (!editor.isDestroyed) {
        editor.setEditable(true, false);
      }
      setOffering(false);
    }
  }

  const offers: Offers = {
    putInPlace: () => void offer(() => putInPlace(noteId)),
    keepAsNew: () =>
      void offer(async () => {
        const note = await keepAsNew(noteId);
        if (place.kind === "space") {
          place.open(note.id);
        } else {
          openNote(note.id);
        }
      }),
    letGo: () => void offer(() => letGo(noteId)),
    offering,
    problem: offerProblem,
  };

  function link(event: FormEvent) {
    event.preventDefault();
    const address = linking?.address.trim() ?? "";
    if (!isWebAddress(address)) {
      setLinking({ address, refused: true });
      return;
    }
    const chain = editor.chain().focus();
    if (editor.state.selection.empty && !editor.isActive("link")) {
      // What is typed after the address is not part of the link.
      chain
        .insertContent({
          type: "text",
          text: address,
          marks: [{ type: "link", attrs: { href: address } }],
        })
        .unsetMark("link")
        .run();
    } else {
      chain.extendMarkRange("link").setLink({ href: address }).run();
    }
    setLinking(undefined);
  }

  function unlink() {
    editor.chain().focus().extendMarkRange("link").unsetLink().run();
    setLinking(undefined);
  }

  const chipLinked = here.chip === undefined ? undefined : ready.linked.get(here.chip);
  const [strange] = useState(() => unheld(editor, start.markdown));

  const keepingNote = (
    <KeepingNote noteId={noteId} keeping={ready.keeping} typing={typing} offers={offers} />
  );
  const refusedNote = refusals.length > 0 && (
    <p className="keeping failed refused-passages" role="alert">
      {say(REFUSED_PASSAGES)(refusals)}
    </p>
  );
  const controls = (
    <>
      <NoteTools
        ref={toolbar}
        editor={editor}
        linking={here.address !== undefined}
        onLink={() => acts.current?.askLink()}
      />
      {linking !== undefined && (
        <form className="note-linking" onSubmit={link}>
          <input
            ref={addressField}
            type="url"
            aria-label={say(LINK_ADDRESS)}
            placeholder="https://"
            value={linking.address}
            onChange={(event) => setLinking({ address: event.target.value, refused: false })}
            onKeyDown={(event) => {
              // Escape is the field's alone, and does not also collapse a sheet the note is in.
              if (event.key === "Escape") {
                event.preventDefault();
                setLinking(undefined);
                editor.commands.focus();
              }
            }}
          />
          <button className="primary">{say(CONFIRM)}</button>
          {here.address !== undefined && (
            <button type="button" onClick={unlink}>
              {say(UNLINK)}
            </button>
          )}
          <button
            type="button"
            className="quiet"
            onClick={() => {
              setLinking(undefined);
              editor.commands.focus();
            }}
          >
            {say(CANCEL)}
          </button>
          {linking.refused && (
            <p className="status failed" role="alert">
              {say(NO_WEB_ADDRESS)}
            </p>
          )}
        </form>
      )}
    </>
  );
  const unheldNote = strange.length > 0 && (
    <p className="status note-unheld">{say(UNHELD)(strange.map((kind) => say(kind)))}</p>
  );
  const titleInput = (
    <input
      ref={titleField}
      className="note-title"
      aria-label={say(TITLE)}
      placeholder={say(TITLE)}
      maxLength={TITLE_CHARACTERS}
      value={title}
      onChange={(event) => retitle(event.target.value)}
      onCompositionStart={() => {
        written.current.composingTitle = true;
      }}
      onCompositionEnd={(event) => {
        written.current.composingTitle = false;
        if (event.currentTarget.value !== written.current.title) {
          retitle(event.currentTarget.value);
        }
      }}
      onKeyDown={(event) => {
        // Enter ends the title, as Tab does, unless it ends a word an input method composes.
        if (
          event.key === "Enter" &&
          !written.current.composingTitle &&
          !event.nativeEvent.isComposing &&
          event.nativeEvent.keyCode !== COMPOSING_KEY_CODE
        ) {
          event.preventDefault();
          // Focused at once, so that the keys that follow go into the text, not the title.
          editor.view.focus();
          editor.commands.setTextSelection(Selection.atStart(editor.state.doc).from);
        }
      }}
      onBlur={() => handInTyped(false)}
    />
  );
  const body = <EditorContent editor={editor} className="note-body" />;
  const hereNote = (
    <>
      {chipLinked !== undefined && here.chip !== undefined && (
        <p className="note-here">
          <span>
            {say(CITATION_HERE)}
            {chipLinked.title}
          </span>
          <button onClick={() => press(here.chip ?? "")} title="Alt+Enter">
            {say(SHOW_PASSAGE)}
          </button>
        </p>
      )}
      {here.address !== undefined && here.chip === undefined && (
        <p className="note-here">
          <span>
            {say(LINK_HERE)}
            {here.address}
          </span>
          {isWebAddress(here.address) && (
            <a href={here.address} target="_blank" rel="noreferrer noopener">
              {say(OPEN_IN_TAB)}
            </a>
          )}
          <button onClick={() => acts.current?.askLink()}>{say(CHANGE_LINK)}</button>
        </p>
      )}
    </>
  );

  if (place.kind === "side") {
    return (
      <div className="note-editor" ref={root}>
        <header>
          <Back ref={back} />
          {keepingNote}
          {refusedNote}
          {controls}
        </header>
        {unheldNote}
        {titleInput}
        {body}
        {hereNote}
      </div>
    );
  }
  // In the notes space the head says where the note is, how it is kept and what acts on it; the
  // title, the controls of the text and the text stand under it at the width the reader's text
  // is set at, the controls held under the head while the text scrolls.
  return (
    <div className="note-editor" data-place="space" ref={root}>
      <div className="note-head">
        {place.back}
        <p className="note-where">
          <span>{say(NOTES)}</span>
          <span aria-hidden="true">/</span>
          <span className="note-where-title">{title.trim() || say(UNTITLED_NOTE)}</span>
        </p>
        {keepingNote}
        {place.controls}
      </div>
      {refusedNote}
      {unheldNote}
      <div className="note-page">
        {titleInput}
        <div className="note-controls">{controls}</div>
        {body}
      </div>
      {hereNote}
    </div>
  );
}

// The head an editor has before its note is read, or where it cannot be: the way back beside
// the reader, and in the notes space where the note is.
function Head({ place }: { place: EditorPlace }) {
  const say = useWords();
  if (place.kind === "side") {
    return (
      <header>
        <Back />
      </header>
    );
  }
  return (
    <div className="note-head">
      {place.back}
      <p className="note-where">{say(NOTES)}</p>
    </div>
  );
}

export default function NoteEditor({ noteId, place }: Shown) {
  const say = useWords();
  useOpening(noteId, place.kind);
  const session = useSession(noteId);
  // The reading of the note this opening first draws: an editor of a later one, as after the note
  // is read again, goes on where the reader is.
  const first = useRef<number>(undefined);
  if (session?.state === "ready") {
    first.current ??= session.reading;
  }
  const spaced = place.kind === "space" ? "space" : undefined;
  if (session?.state === "failed") {
    return (
      <div className="note-editor" data-place={spaced}>
        <Head place={place} />
        <p className="status failed">
          {session.reason}
          {!session.gone && (
            <button onClick={() => void freshen(noteId).catch(() => undefined)}>
              {say(RETRY)}
            </button>
          )}
        </p>
      </div>
    );
  }
  if (session?.state !== "ready") {
    return (
      <div className="note-editor" data-place={spaced}>
        <Head place={place} />
        <p className="status">{say(OPENING_NOTE)}</p>
      </div>
    );
  }
  // Each reading of the note is written in an editor of its own.
  return (
    <Writing
      key={session.reading}
      noteId={noteId}
      place={place}
      ready={session}
      anew={session.reading === first.current}
    />
  );
}
