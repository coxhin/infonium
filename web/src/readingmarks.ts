import { useEffect, useRef, useSyncExternalStore } from "react";
import {
  deleteItem,
  emptyTrash,
  markItem,
  putMarkBack,
  requestReason,
  restoreItem,
  trashItem,
  type ItemEntry,
  type MarkKind,
} from "./client";
import { itemTitle } from "./entry";
import type { Words } from "./words";

// Reading marks and the trash, as the page changes them: each change is asked of the service, told
// to every part that shows items, so that the lists, the sidebar's counts and the reader follow it
// at once, and, for a mark set or cleared and an item moved to the trash, offered back by the line
// at the window's foot (undoline.tsx), whose 撤销 puts back exactly what was before.

// What a change told the parts that show items: an item as the service answered it after the
// change, one deleted for good, or the trash emptied, with the items that stayed in it; or an item
// the reader saw, as the service answered that, which the reader alone takes up.
export type MarksChange =
  | { kind: "changed"; entry: ItemEntry }
  | { kind: "seen"; entry: ItemEntry }
  | { kind: "deleted"; itemId: string }
  | { kind: "emptied"; left: ItemEntry[] };

// How long the line offers a change back, in milliseconds, while neither the pointer nor the
// keyboard is in it.
export const OFFERED_MS = 5000;

// What the line at the window's foot says: a change, with 撤销, or why a change or its undoing
// was not made. Each offer is told from the one before, so that a later one takes its place.
export type Offer = {
  number: number;
  said: Words;
  undo: (() => Promise<void>) | undefined;
  state: "offered" | "undoing" | "failed";
};

const changeListeners = new Set<(change: MarksChange) => void>();
const offerListeners = new Set<() => void>();
let offer: Offer | undefined;
let offers = 0;

function tell(change: MarksChange): void {
  changeListeners.forEach((heard) => heard(change));
}

// Calls the function given with every change made from this page, for as long as the part that
// gives it is drawn.
export function useMarksHeard(heard: (change: MarksChange) => void): void {
  const latest = useRef(heard);
  latest.current = heard;
  useEffect(() => {
    const listener = (change: MarksChange) => latest.current(change);
    changeListeners.add(listener);
    return () => {
      changeListeners.delete(listener);
    };
  }, []);
}

// Tells of an item the reader saw, as the service answered it: the reader's own entry of it,
// read as it was opened, unseen, then says when it was seen, as what a change of its marks
// offers back has to.
export function tellSeen(entry: ItemEntry): void {
  tell({ kind: "seen", entry });
}

function showOffer(next: Offer | undefined): void {
  offer = next;
  offerListeners.forEach((notify) => notify());
}

function onOffer(notify: () => void): () => void {
  offerListeners.add(notify);
  return () => {
    offerListeners.delete(notify);
  };
}

// The line's offer, if one stands.
export function useOffer(): Offer | undefined {
  return useSyncExternalStore(onOffer, () => offer);
}

function offerBack(said: Words, undo: () => Promise<void>): void {
  offers += 1;
  showOffer({ number: offers, said, undo, state: "offered" });
}

// Says on the line why something was not done, in place of any offer.
export function sayNotDone(said: Words): void {
  offers += 1;
  showOffer({ number: offers, said, undo: undefined, state: "failed" });
}

// Says on the line what was done that is not offered back, as an item restored.
function sayDone(said: Words): void {
  offers += 1;
  showOffer({ number: offers, said, undo: undefined, state: "offered" });
}

// The offer of that number goes, as its time is over or it was taken.
export function withdrawOffer(number: number): void {
  if (offer?.number === number) {
    showOffer(undefined);
  }
}

// Takes the offer back: what it offered is put back, and the line goes; where the service refuses,
// the line says why.
export function takeOffer(number: number): void {
  const taken = offer;
  if (taken?.number !== number || taken.undo === undefined || taken.state !== "offered") {
    return;
  }
  showOffer({ ...taken, state: "undoing" });
  taken.undo().then(
    () => withdrawOffer(number),
    (error: unknown) => {
      if (offer?.number === number) {
        sayNotDone(notUndone(requestReason(error)));
      }
    },
  );
}

const NOT_UNDONE: Words<(reason: string) => string> = {
  zh: (reason) => `没有撤销：${reason}`,
  en: (reason) => `Not undone: ${reason}`,
};
const NOT_DONE: Words<(reason: string) => string> = {
  zh: (reason) => `没有做到：${reason}`,
  en: (reason) => `Not done: ${reason}`,
};

function notUndone(reason: string): Words {
  return { zh: NOT_UNDONE.zh(reason), en: NOT_UNDONE.en(reason) };
}

// Why a change was not made, as the line says it.
export function notDone(error: unknown): Words {
  const reason = requestReason(error);
  return { zh: NOT_DONE.zh(reason), en: NOT_DONE.en(reason) };
}

// What the line says of each change, by the item's title.
const MARKED: Record<MarkKind, Words<(title: string) => string>> = {
  later: { zh: (title) => `已把《${title}》放进稍后读`, en: (title) => `“${title}” marked to read later` },
  archive: { zh: (title) => `已把《${title}》归档`, en: (title) => `“${title}” archived` },
};
const UNMARKED: Record<MarkKind, Words<(title: string) => string>> = {
  later: {
    zh: (title) => `已把《${title}》移出稍后读`,
    en: (title) => `“${title}” no longer marked to read later`,
  },
  archive: {
    zh: (title) => `已把《${title}》移出归档`,
    en: (title) => `“${title}” taken out of the archive`,
  },
};
const TRASHED: Words<(title: string) => string> = {
  zh: (title) => `已把《${title}》移到回收站`,
  en: (title) => `“${title}” moved to the trash`,
};
const RESTORED: Words<(title: string) => string> = {
  zh: (title) => `已恢复《${title}》`,
  en: (title) => `“${title}” restored`,
};
const DELETED: Words<(title: string) => string> = {
  zh: (title) => `已永久删除《${title}》`,
  en: (title) => `“${title}” deleted for good`,
};
const EMPTIED: Words = { zh: "已清空回收站", en: "The trash is emptied" };
const LEFT_IN_TRASH: Words<(count: number) => string> = {
  zh: (count) => `回收站里还有 ${count} 篇正在读取或正被提问，没有删除；完成后再清空一次。`,
  en: (count) =>
    `${count === 1 ? "1 item is" : `${count} items are`} being read or asked about, and stayed in the trash; empty it again once that is done.`,
};

function saidOf(words: Words<(title: string) => string>, title: string): Words {
  return { zh: words.zh(title), en: words.en(title) };
}

// Gives the item the mark, or clears the one it has (null), and offers back its mark and when it
// was seen as they were.
export async function setMark(entry: ItemEntry, mark: MarkKind | null): Promise<ItemEntry> {
  const { mark: before, seen } = entry;
  const after = await markItem(entry.id, mark);
  tell({ kind: "changed", entry: after });
  const title = itemTitle(entry);
  const said =
    mark === null
      ? before === null
        ? undefined
        : saidOf(UNMARKED[before.kind], title)
      : saidOf(MARKED[mark], title);
  if (said !== undefined) {
    offerBack(said, async () => {
      tell({ kind: "changed", entry: await putMarkBack(entry.id, before, seen) });
    });
  }
  return after;
}

// Moves the item to the trash, and offers it back as it was.
export async function moveToTrash(entry: ItemEntry): Promise<ItemEntry> {
  const after = await trashItem(entry.id);
  tell({ kind: "changed", entry: after });
  offerBack(saidOf(TRASHED, itemTitle(entry)), async () => {
    tell({ kind: "changed", entry: await restoreItem(entry.id) });
  });
  return after;
}

// Restores the item from the trash as it was moved there.
export async function restoreFromTrash(entry: ItemEntry): Promise<ItemEntry> {
  const back = await restoreItem(entry.id);
  tell({ kind: "changed", entry: back });
  sayDone(saidOf(RESTORED, itemTitle(back)));
  return back;
}

// Deletes an item in the trash for good.
export async function deleteForGood(entry: ItemEntry): Promise<void> {
  await deleteItem(entry.id);
  tell({ kind: "deleted", itemId: entry.id });
  sayDone(saidOf(DELETED, itemTitle(entry)));
}

// Empties the trash; what stays in it, as an item being read, is answered, and said.
export async function emptyTheTrash(): Promise<ItemEntry[]> {
  const left = await emptyTrash();
  tell({ kind: "emptied", left });
  if (left.length === 0) {
    sayDone(EMPTIED);
  } else {
    sayNotDone({ zh: LEFT_IN_TRASH.zh(left.length), en: LEFT_IN_TRASH.en(left.length) });
  }
  return left;
}

const DAY_MS = 24 * 60 * 60 * 1000;

// How many days an item has left in the trash, counted up: one deleted within the day has one
// left.
export function daysLeft(deleted: string, now: Date): number {
  return Math.max(1, Math.ceil((Date.parse(deleted) - now.getTime()) / DAY_MS));
}
