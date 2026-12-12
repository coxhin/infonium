import { useEffect, useRef, useState } from "react";
import {
  listNotes,
  readCitingNotes,
  requestReason,
  type ItemEntry,
  type Media,
  type NoteEntry,
} from "./client";
import { KEEP } from "./commonwords";
import { itemTitle } from "./entry";
import { noteLink } from "./links";
import { Popup, useToggled, type Opening } from "./menu";
import { noteName } from "./notelist";
import { usePress } from "./pressing";
import { daysLeft, deleteForGood, deleteNamed, restoreFromTrash } from "./readingmarks";
import type { MediaChoice } from "./sidebarselection";
import { toldDay, useNow } from "./when";
import { useWords, type Say, type Words } from "./words";
import "./trashing.css";

// The trash, where the reading space shows it: the question asked before an item, or the items
// the trash's list shows, are deleted for good, which names the notes that lose citations by it;
// 清空回收站, or, while the list shows items of one type, the press that deletes those; the bar
// over an item opened from the trash; and what the trash's list says of each item.

export const DELETE_FOR_GOOD: Words = { zh: "永久删除", en: "Delete for good" };
export const ASK_DELETE: Words = { zh: "永久删除…", en: "Delete for good…" };
export const RESTORE: Words = { zh: "恢复", en: "Restore" };
const EMPTY_TRASH: Words = { zh: "清空回收站", en: "Empty trash" };
const DELETING: Words = { zh: "正在删除…", en: "Deleting…" };
const NOT_DELETED: Words = { zh: "没有删除：", en: "Not deleted: " };
const RESTORING: Words = { zh: "正在恢复…", en: "Restoring…" };
const NOT_RESTORED: Words = { zh: "没有恢复：", en: "Not restored: " };
// The trash keeps an item thirty days (TRASH_KEPT in marks.py).
export const KEPT_THIRTY_DAYS: Words = {
  zh: "放进来 30 天后连同文件一起删掉。",
  en: "Items are deleted with their files 30 days after they were moved here.",
};
// What the trash's list says of an item in place of where it came from: the day it was moved
// there, as a day is told in a list, and the days it has left.
const TRASHED_ON: Words<(day: string, days: number) => string> = {
  zh: (day, days) => `删于 ${day} · 还剩 ${days} 天`,
  en: (day, days) => `Trashed ${day} · ${days === 1 ? "1 day" : `${days} days`} left`,
};
const IN_TRASH: Words<(days: number) => string> = {
  zh: (days) => `它在回收站里，还剩 ${days} 天，到期连同文件一起删掉。`,
  en: (days) =>
    `This item is in the trash. In ${days === 1 ? "1 day" : `${days} days`} it is deleted with its files.`,
};
const ASK_ONE: Words<(title: string) => string> = {
  zh: (title) => `永久删除《${title}》？它的原文、文件、摘要、译文、高亮和对话都会一起删掉，不能恢复。`,
  en: (title) =>
    `Delete “${title}” for good? Its text, files, digests, translations, highlights and conversation go with it, and cannot be restored.`,
};
const ASK_ALL: Words<(count: number) => string> = {
  zh: (count) => `清空回收站？其中 ${count} 篇连同原文、文件、摘要、译文、高亮和对话都会删掉，不能恢复。`,
  en: (count) =>
    `Empty the trash? Its ${count === 1 ? "item goes" : `${count} items go`} with their text, files, digests, translations, highlights and conversations, and cannot be restored.`,
};
// The items of one type that the trash's list shows, as the press and the question count them,
// in place of the whole trash, which they do not empty.
const COUNTED: Record<Media, { zh: string; en: readonly [string, string] }> = {
  web: { zh: "个网页", en: ["web page", "web pages"] },
  pdf: { zh: "个 PDF", en: ["PDF", "PDFs"] },
  recording: { zh: "段录音", en: ["recording", "recordings"] },
};
function deleteShown(media: Media): Words<(count: number) => string> {
  const { zh, en } = COUNTED[media];
  return {
    zh: (count) => `删除这 ${count} ${zh}`,
    en: (count) => (count === 1 ? `Delete this ${en[0]}` : `Delete these ${count} ${en[1]}`),
  };
}
function askShown(media: Media): Words<(count: number) => string> {
  const { zh, en } = COUNTED[media];
  return {
    zh: (count) =>
      `永久删除回收站里这 ${count} ${zh}？${count === 1 ? "它" : "它们"}连同原文、文件、摘要、译文、高亮和对话都会删掉，不能恢复；其他类型的仍留在回收站里。`,
    en: (count) =>
      count === 1
        ? `Delete this ${en[0]} in the trash for good? It goes with its text, files, digests, translations, highlights and conversation, and cannot be restored; items of other types stay in the trash.`
        : `Delete these ${count} ${en[1]} in the trash for good? They go with their text, files, digests, translations, highlights and conversations, and cannot be restored; items of other types stay in the trash.`,
  };
}
// What the press that deletes the items the trash's list shows says: 清空回收站 where the list
// shows them all.
function shownPress(media: MediaChoice, count: number, say: Say): string {
  return media === "any" ? say(EMPTY_TRASH) : say(deleteShown(media))(count);
}
const LOOKING: Words = { zh: "正在查看引用它的笔记…", en: "Looking for notes that cite it…" };
const LOOKING_ALL: Words = {
  zh: "正在查看引用它们的笔记…",
  en: "Looking for notes that cite them…",
};
const UNLOOKED: Words = {
  zh: "没有查到哪些笔记引用了它：",
  en: "The notes that cite it could not be found: ",
};
const NO_NOTE: Words = { zh: "没有笔记引用它。", en: "No note cites it." };
const NO_NOTE_ALL: Words = { zh: "没有笔记引用它们。", en: "No note cites them." };
// The notes that lose citations, each named, after which the sentence goes on.
const LOSING: Words<(count: number) => string> = {
  zh: (count) => (count === 1 ? "这篇笔记的引用会失去来源：" : `这 ${count} 篇笔记的引用会失去来源：`),
  en: (count) =>
    count === 1 ? "This note loses citations: " : `These ${count} notes lose citations: `,
};
const NOTES_KEPT: Words = {
  zh: "笔记本身都会保留，引用处标明来源已删除。",
  en: "The notes themselves stay, their citations marked as of a deleted source.",
};
// The notes that cite an item in the trash, named between the two.
const CITED_BY: Words<(count: number) => string> = {
  zh: (count) => (count === 1 ? "笔记" : `${count} 篇笔记`),
  en: (count) => (count === 1 ? "The note " : `${count} notes, `),
};
const CITES_IT: Words<(count: number) => string> = {
  zh: () => "引用了它；永久删除前会再说一次。",
  en: (count) =>
    `${count === 1 ? " cites" : ", cite"} it; you will be told again before it is deleted for good.`,
};
const NAMES_APART: Words = { zh: "、", en: ", " };
const NOTE_QUOTED: Words<(name: string) => string> = {
  zh: (name) => `《${name}》`,
  en: (name) => `“${name}”`,
};

// What the trash's list says of an item in place of where it came from.
export function trashLine(trash: NonNullable<ItemEntry["trash"]>, now: Date, say: Say): string {
  return say(TRASHED_ON)(toldDay(trash.trashed, now, say), daysLeft(trash.expires, now));
}

// The notes named, each a link into the notes space.
function NoteLinks({ notes }: { notes: NoteEntry[] }) {
  const say = useWords();
  return (
    <>
      {notes.map((note, at) => (
        <span key={note.id}>
          {at > 0 && say(NAMES_APART)}
          <a href={noteLink(note.id)} dir="auto">
            {say(NOTE_QUOTED)(noteName(note.title, note.opening, say))}
          </a>
        </span>
      ))}
    </>
  );
}

type Citing =
  | { state: "looking" }
  | { state: "found"; notes: NoteEntry[] }
  | { state: "unfound"; reason: string };

// The notes that cite the items given, read as the question is asked: of one item, by the item;
// of several, from the list of notes. Other items given are looked for anew.
function useCiting(itemIds: readonly string[]): Citing {
  const key = itemIds.join(" ");
  const [citing, setCiting] = useState<{ key: string; citing: Citing }>({
    key,
    citing: { state: "looking" },
  });
  useEffect(() => {
    let current = true;
    const [only] = itemIds;
    const reading =
      itemIds.length === 1 && only !== undefined
        ? readCitingNotes(only)
        : listNotes().then((notes) =>
            notes.filter((note) => note.items.some((item) => itemIds.includes(item))),
          );
    reading.then(
      (notes) => current && setCiting({ key, citing: { state: "found", notes } }),
      (error: unknown) =>
        current && setCiting({ key, citing: { state: "unfound", reason: requestReason(error) } }),
    );
    return () => {
      current = false;
    };
  }, [key]);
  return citing.key === key ? citing.citing : { state: "looking" };
}

// What the question says of the notes that lose citations.
function CitingSaid({ citing, several }: { citing: Citing; several: boolean }) {
  const say = useWords();
  switch (citing.state) {
    case "looking":
      return <p className="status">{say(several ? LOOKING_ALL : LOOKING)}</p>;
    case "unfound":
      return (
        <p className="status failed">
          {say(UNLOOKED)}
          {citing.reason}
        </p>
      );
    case "found":
      return citing.notes.length === 0 ? (
        <p>{say(several ? NO_NOTE_ALL : NO_NOTE)}</p>
      ) : (
        <p className="losing">
          {say(LOSING)(citing.notes.length)}
          <NoteLinks notes={citing.notes} />
          {say(PERIOD)}
          {say(NOTES_KEPT)}
        </p>
      );
  }
}

const PERIOD: Words = { zh: "。", en: ". " };

// The question asked before items in the trash are deleted for good, in the place of what asked
// it: what goes with them, and the notes that lose citations by it, each a link into the notes
// space. The items are those it was asked of as it opened, which it counts, looks up the notes
// of and deletes, and no other. 保留 holds the keyboard first; the press that deletes does nothing
// until the notes are found, or could not be. A refusal is said in the question, which stays for
// another try.
export function DeleteQuestion({
  opening,
  asked: initial,
  onDeleted,
  onLeave,
}: {
  opening: Opening;
  // One item, or the entries of the type the trash's list shows.
  asked:
    | { kind: "one"; entry: ItemEntry; title: string }
    | { kind: "shown"; entries: ItemEntry[]; media: MediaChoice };
  onDeleted: () => void;
  onLeave: (refocus: boolean) => void;
}) {
  const say = useWords();
  const { press, ask } = usePress();
  // Keep the entries, including their exact times in the trash, through list refreshes and
  // retries. A later entry under the same id needs a new question.
  const [asked] = useState(initial);
  const itemIds = asked.kind === "one" ? [asked.entry.id] : asked.entries.map((entry) => entry.id);
  const media = asked.kind === "one" ? "any" : asked.media;
  const citing = useCiting(itemIds);
  const waiting = press.state === "asking";
  const looking = citing.state === "looking";
  const pressSaid =
    asked.kind === "one" ? say(DELETE_FOR_GOOD) : shownPress(media, itemIds.length, say);
  function deleting(): Promise<void> {
    return asked.kind === "one" ? deleteForGood(asked.entry) : deleteNamed(asked.entries);
  }
  return (
    <Popup key="question" opening={opening} role="dialog" label={pressSaid} onLeave={onLeave}>
      <div className="delete-question">
        <p>
          {asked.kind === "one"
            ? say(ASK_ONE)(asked.title)
            : media === "any"
              ? say(ASK_ALL)(itemIds.length)
              : say(askShown(media))(itemIds.length)}
        </p>
        <CitingSaid citing={citing} several={itemIds.length > 1} />
        <div className="choices">
          <button
            className="danger"
            aria-disabled={waiting || looking}
            onClick={() => {
              if (!looking) {
                ask(deleting, onDeleted);
              }
            }}
          >
            {waiting ? say(DELETING) : pressSaid}
          </button>
          <button className="quiet" data-autofocus onClick={() => onLeave(true)}>
            {say(KEEP)}
          </button>
        </div>
        {press.state === "refused" && (
          <p className="status failed" role="alert">
            {say(NOT_DELETED)}
            {press.reason}
          </p>
        )}
      </div>
    </Popup>
  );
}

// 清空回收站, at the head of the trash's list, or, while the list shows items of one type, the
// press that deletes those: it asks first, of the items the list shows as it is pressed. What it
// could not delete, as an item being read, is said by the line at the window's foot
// (readingmarks.ts). Deleted, the keyboard goes where the list says.
export function EmptyTrash({
  entries,
  media,
  onEmptied,
}: {
  entries: ItemEntry[];
  media: MediaChoice;
  onEmptied: () => void;
}) {
  const say = useWords();
  const { control, opening, leave } = useToggled("right");
  return (
    <>
      <button className="danger trash-empty" aria-haspopup="dialog" {...control}>
        {shownPress(media, entries.length, say)}
      </button>
      {opening !== undefined && (
        <DeleteQuestion
          opening={opening}
          asked={{ kind: "shown", entries, media }}
          onDeleted={() => {
            leave(false);
            onEmptied();
          }}
          onLeave={leave}
        />
      )}
    </>
  );
}

// The bar at the reader's top over an item opened from the trash: that it is there, how many days
// it has left, the notes that cite it, each a link into the notes space, and 恢复 and 永久删除,
// which asks first. Restored, the bar goes, and the keyboard, where it was in the bar, goes where
// the reader says; deleted, the reader goes to the trash's list (app.tsx).
export function TrashBar({
  entry,
  trash,
  onRestored,
}: {
  entry: ItemEntry;
  trash: NonNullable<ItemEntry["trash"]>;
  onRestored: () => void;
}) {
  const say = useWords();
  const now = useNow();
  const citing = useCiting([entry.id]);
  const restoring = usePress();
  const own = useRef<HTMLDivElement>(null);
  const { control, opening, leave } = useToggled("right");
  const notes = citing.state === "found" ? citing.notes : [];
  const said = say(IN_TRASH)(daysLeft(trash.expires, now));

  function restore() {
    restoring.ask(
      () => restoreFromTrash(entry),
      () => {
        if (own.current?.contains(document.activeElement) === true) {
          onRestored();
        }
      },
    );
  }

  return (
    <div ref={own} className="trash-bar" role="group" aria-label={said}>
      <div className="trash-said">
        <p className="trash-days">{said}</p>
        {notes.length > 0 && (
          <p className="trash-cited">
            {say(CITED_BY)(notes.length)}
            <NoteLinks notes={notes} />
            {say(CITES_IT)(notes.length)}
          </p>
        )}
        {restoring.press.state === "refused" && (
          <p className="status failed" role="alert">
            {say(NOT_RESTORED)}
            {restoring.press.reason}
          </p>
        )}
      </div>
      <div className="trash-choices">
        <button aria-disabled={restoring.press.state === "asking"} onClick={restore}>
          {say(restoring.press.state === "asking" ? RESTORING : RESTORE)}
        </button>
        <button className="danger" aria-haspopup="dialog" {...control}>
          {say(DELETE_FOR_GOOD)}
        </button>
      </div>
      {opening !== undefined && (
        <DeleteQuestion
          opening={opening}
          asked={{ kind: "one", entry, title: itemTitle(entry) }}
          onDeleted={() => leave(false)}
          onLeave={leave}
        />
      )}
    </div>
  );
}
