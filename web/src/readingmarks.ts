import { useEffect, useRef, useSyncExternalStore } from "react";
import {
  Refused,
  deleteFromTrash,
  deleteItem,
  markItem,
  putMarkBack,
  readEntry,
  requestReason,
  restoreItem,
  trashItem,
  type ItemEntry,
  type MarkKind,
} from "./client";
import { itemTitle } from "./entry";
import { wordsNow, type Words } from "./words";

// Reading marks and the trash, as the page changes them: each change is asked of the service, told
// to every part that shows items, so that the lists, the sidebar's counts and the reader follow it
// at once, and, for a mark set or cleared and an item moved to the trash, offered back by the line
// at the window's foot (undoline.tsx), whose 撤销 puts back exactly what was before.

// What a change told the parts that show items: an item as the service answered it after the
// change, one deleted for good, or items of the trash named to be deleted for good, with those of
// them that stayed in the library as the service answered them; or an item the reader saw, as the
// service answered that, which the reader alone takes up.
export type MarksChange =
  | { kind: "changed"; entry: ItemEntry }
  | { kind: "seen"; entry: ItemEntry }
  | { kind: "deleted"; itemId: string }
  | { kind: "deletedEach"; named: readonly string[]; stayed: ItemEntry[] };

// Whether the change deleted the item for good: by itself, or as one of those named that did not
// stay in the library.
export function deletesForGood(change: MarksChange, itemId: string): boolean {
  switch (change.kind) {
    case "deleted":
      return change.itemId === itemId;
    case "deletedEach":
      return change.named.includes(itemId) && !change.stayed.some((entry) => entry.id === itemId);
    default:
      return false;
  }
}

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
export function sayDone(said: Words): void {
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
        sayNotDone(saidWith(NOT_UNDONE, error));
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
// Why the service refused a change of an item's marks or the trash, where the page can say it in
// its own words: the item is no longer in the library, or it is in the trash, where it takes no
// mark (statuses 404 and 409 of api.py).
const NOT_FOUND = 404;
const CONFLICT = 409;
const STALE = 412;
const GONE: Words = { zh: "它已经永久删除了", en: "it has been deleted for good" };
const TRASHED_NOW: Words = {
  zh: "它在回收站里，恢复以后才能标记",
  en: "it is in the trash, and takes a mark only once restored",
};

function saidWith(words: Words<(reason: string) => string>, error: unknown): Words {
  const own =
    error instanceof Refused && error.status === NOT_FOUND
      ? GONE
      : error instanceof Refused && error.status === CONFLICT
        ? TRASHED_NOW
        : undefined;
  if (own !== undefined) {
    return { zh: words.zh(own.zh), en: words.en(own.en) };
  }
  const reason = requestReason(error);
  return { zh: words.zh(reason), en: words.en(reason) };
}

// Why a change was not made, as the line says it.
export function notDone(error: unknown): Words {
  return saidWith(NOT_DONE, error);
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
const DELETED_EACH: Words<(count: number) => string> = {
  zh: (count) => `已永久删除 ${count} 篇`,
  en: (count) => (count === 1 ? "1 item deleted for good" : `${count} items deleted for good`),
};
// Of the items named, those that stayed in the trash, and those that had left it, as restored
// from another window, which are not deleted. Why one stayed, as its reading or a question about
// it, or a fault, the answer does not tell.
const LEFT_IN_TRASH: Words<(count: number) => string> = {
  zh: (count) => `有 ${count} 篇没有删除，还在回收站里；请稍后再删一次。`,
  en: (count) =>
    count === 1
      ? "1 item was not deleted and is still in the trash; try again later."
      : `${count} items were not deleted and are still in the trash; try again later.`,
};
const LEFT_THE_TRASH: Words<(count: number) => string> = {
  zh: (count) => `有 ${count} 篇已经不在回收站里，没有删除。`,
  en: (count) =>
    `${count === 1 ? "1 item was" : `${count} items were`} no longer in the trash, and not deleted.`,
};
const TRASHED_AGAIN: Words<(count: number) => string> = {
  zh: (count) => `有 ${count} 篇重新移入了回收站，已保留。如要删除，请重新确认。`,
  en: (count) =>
    count === 1
      ? "1 item was moved back to the trash and kept. Confirm again to delete it."
      : `${count} items were moved back to the trash and kept. Confirm again to delete them.`,
};
const SAID_APART: Words = { zh: "", en: " " };

function saidOf(words: Words<(title: string) => string>, title: string): Words {
  return { zh: words.zh(title), en: words.en(title) };
}

// Gives the item the mark, or clears the one it has (null), and offers back its mark and when it
// was seen as the service held them before, whatever this page showed of them.
export async function setMark(entry: ItemEntry, mark: MarkKind | null): Promise<ItemEntry> {
  const { entry: after, before } = await markItem(entry.id, mark);
  tell({ kind: "changed", entry: after });
  const title = itemTitle(after);
  const said =
    mark === null
      ? before.mark === null
        ? undefined
        : saidOf(UNMARKED[before.mark.kind], title)
      : saidOf(MARKED[mark], title);
  if (said !== undefined) {
    offerBack(said, async () => {
      tell({ kind: "changed", entry: await putMarkBack(entry.id, before) });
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

// Send the service's exact time back. A browser Date would drop the microseconds.
function trashedAt(entry: ItemEntry): string {
  if (entry.trash === null) {
    throw new Error(wordsNow(LEFT_THE_TRASH)(1));
  }
  return entry.trash.trashed;
}

// A later visit to the trash ends this question. Show the entry as it is now, so a fresh
// question can be asked of it without waiting for the list to refresh.
export async function deleteForGood(entry: ItemEntry): Promise<void> {
  try {
    await deleteItem(entry.id, trashedAt(entry));
  } catch (error) {
    if (!(error instanceof Refused && error.status === STALE)) {
      throw error;
    }
    const now = await readEntry(entry.id);
    tell({ kind: "changed", entry: now });
    const said = now.trash === null ? LEFT_THE_TRASH : TRASHED_AGAIN;
    sayNotDone({ zh: said.zh(1), en: said.en(1) });
    return;
  }
  tell({ kind: "deleted", itemId: entry.id });
  sayDone(saidOf(DELETED, itemTitle(entry)));
}

// Deletes for good the items of the trash named, as a question counted them, and no other; those
// of them that stayed, as an item being read, are said.
export async function deleteNamed(entries: readonly ItemEntry[]): Promise<void> {
  const items = Object.fromEntries(entries.map((entry) => [entry.id, trashedAt(entry)]));
  const named = Object.keys(items);
  const stayed = await deleteFromTrash(items);
  tell({ kind: "deletedEach", named, stayed });
  const deleted = named.length - stayed.length;
  if (stayed.length === 0) {
    sayDone({ zh: DELETED_EACH.zh(deleted), en: DELETED_EACH.en(deleted) });
    return;
  }
  const left = stayed.filter((entry) => entry.trash === null).length;
  const again = stayed.filter(
    (entry) => entry.trash !== null && entry.trash.trashed !== items[entry.id],
  ).length;
  const inTrash = stayed.length - left - again;
  const parts: Words[] = [
    ...(deleted > 0
      ? [{ zh: `${DELETED_EACH.zh(deleted)}；`, en: `${DELETED_EACH.en(deleted)}.` }]
      : []),
    ...(inTrash > 0 ? [{ zh: LEFT_IN_TRASH.zh(inTrash), en: LEFT_IN_TRASH.en(inTrash) }] : []),
    ...(left > 0 ? [{ zh: LEFT_THE_TRASH.zh(left), en: LEFT_THE_TRASH.en(left) }] : []),
    ...(again > 0 ? [{ zh: TRASHED_AGAIN.zh(again), en: TRASHED_AGAIN.en(again) }] : []),
  ];
  sayNotDone({
    zh: parts.map((part) => part.zh).join(SAID_APART.zh),
    en: parts.map((part) => part.en).join(SAID_APART.en),
  });
}

const DAY_MS = 24 * 60 * 60 * 1000;

// How many days an item has left in the trash, counted up: one deleted within the day has one
// left.
export function daysLeft(expires: string, now: Date): number {
  return Math.max(1, Math.ceil((Date.parse(expires) - now.getTime()) / DAY_MS));
}
