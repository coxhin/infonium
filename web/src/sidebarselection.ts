import type { Folder, ItemEntry, Media, Subscription } from "./client";
import { isNew } from "./entry";
import { byName } from "./nameorder";
import type { Say, Words } from "./words";

// What the sidebar has selected, which the list column shows: every item, the new ones, those
// marked later, the hand-added items in no folder, one folder, one subscription, the archived
// items, or the trash.
export type Selection =
  | { kind: "all" }
  | { kind: "new" }
  | { kind: "later" }
  | { kind: "unfiled" }
  | { kind: "folder"; folderId: string }
  | { kind: "subscription"; subscriptionId: string }
  | { kind: "archive" }
  | { kind: "trash" };

// The selections the sidebar names by a word of their own, in the order they stand.
export type FixedKind = "all" | "new" | "later" | "unfiled" | "archive" | "trash";

export const ALL: Selection = { kind: "all" };

// The media the sidebar narrows its counts and the lists to, or every media.
export type MediaChoice = Media | "any";

// The media as the sidebar offers them to choose, each the items of that media.
export const MEDIA_CHOICE_NAMES: Record<MediaChoice, Words> = {
  any: { zh: "所有类型", en: "All types" },
  web: { zh: "网页", en: "Web pages" },
  pdf: { zh: "PDF", en: "PDFs" },
  recording: { zh: "录音", en: "Recordings" },
};
export const MEDIA_CHOICES = Object.keys(MEDIA_CHOICE_NAMES) as MediaChoice[];

// The media of one item, as its row names it.
export const ITEM_MEDIA_NAMES: Record<Media, Words> = {
  web: { zh: "网页", en: "Web page" },
  pdf: { zh: "PDF", en: "PDF" },
  recording: { zh: "录音", en: "Recording" },
};

// How the sidebar orders folders and subscriptions: by name, or by count of new items, the
// largest first.
export type Order = "name" | "new";

export const FIXED_NAMES: Record<FixedKind, Words> = {
  all: { zh: "全部", en: "All items" },
  new: { zh: "新来源", en: "New items" },
  later: { zh: "稍后读", en: "Read later" },
  unfiled: { zh: "未分类", en: "Unfiled" },
  archive: { zh: "归档", en: "Archive" },
  trash: { zh: "回收站", en: "Trash" },
};
// A count of new items, as a row of the sidebar and the rail say it.
export const NEW_ITEMS: Words<(count: number) => string> = {
  zh: (count) => `${count} 篇新来源`,
  en: (count) => (count === 1 ? "1 new item" : `${count} new items`),
};
const FOLDER: Words = { zh: "分类", en: "Folder" };
const SUBSCRIPTION: Words = { zh: "订阅", en: "Subscription" };

export function sameSelection(one: Selection, other: Selection): boolean {
  return keyOf(one) === keyOf(other);
}

// A selection written as one string: what the browser keeps of it, and the key of its row.
export function keyOf(selection: Selection): string {
  switch (selection.kind) {
    case "folder":
      return `folder:${selection.folderId}`;
    case "subscription":
      return `subscription:${selection.subscriptionId}`;
    default:
      return selection.kind;
  }
}

export function selectionOfKey(key: string): Selection | undefined {
  const [kind, id] = key.split(/:(.*)/s);
  switch (kind) {
    case "all":
    case "new":
    case "later":
    case "unfiled":
    case "archive":
    case "trash":
      return id === undefined ? { kind } : undefined;
    case "folder":
      return id === undefined || id === "" ? undefined : { kind, folderId: id };
    case "subscription":
      return id === undefined || id === "" ? undefined : { kind, subscriptionId: id };
    default:
      return undefined;
  }
}

// The subscription an item follows: the one that brought it, while it is there. An item that
// follows none is hand-added.
export function followed(entry: ItemEntry, present: ReadonlySet<string>): string | undefined {
  return entry.origin.kind === "subscribed" && present.has(entry.origin.subscription)
    ? entry.origin.subscription
    : undefined;
}

export function isOfMedia(entry: ItemEntry, media: MediaChoice): boolean {
  return media === "any" || entry.media === media;
}

// The lists the selection a page opens with rests on, each nothing while it is not read: the
// items, the folders there are, and the subscriptions there are.
export type OpeningLists = {
  entries: ItemEntry[] | undefined;
  folders: ReadonlySet<string> | undefined;
  present: ReadonlySet<string> | undefined;
};

// What a list not read yet leaves untold.
type Untold = undefined;

// Whether the selection's folder or subscription is there, where its list is read.
function isThereKnown(selection: Selection, lists: OpeningLists): boolean | Untold {
  switch (selection.kind) {
    case "folder":
      return lists.folders?.has(selection.folderId);
    case "subscription":
      return lists.present?.has(selection.subscriptionId);
    default:
      return true;
  }
}

// The subscription the item follows, or none (null), where the subscriptions it may follow are
// read: an item no subscription brought follows none, whatever they are.
function followedKnown(entry: ItemEntry, lists: OpeningLists): string | null | Untold {
  if (entry.origin.kind !== "subscribed") {
    return null;
  }
  return lists.present === undefined ? undefined : (followed(entry, lists.present) ?? null);
}

// Whether the selection holds the item open, where the lists that tell it are read. The item
// open is seen as soon as the reader has it on show, so that 新来源 holds it no more whichever
// comes first.
function holdsOpened(selection: Selection, entry: ItemEntry, lists: OpeningLists): boolean | Untold {
  switch (selection.kind) {
    case "all":
      return true;
    case "new":
      return false;
    case "later":
    case "archive":
      return entry.mark?.kind === selection.kind;
    case "trash":
      return entry.trash !== null;
    case "folder":
      return entry.folder === selection.folderId;
    case "unfiled": {
      if (entry.folder !== null) {
        return false;
      }
      const subscription = followedKnown(entry, lists);
      return subscription === undefined ? undefined : subscription === null;
    }
    case "subscription": {
      const subscription = followedKnown(entry, lists);
      return subscription === undefined ? undefined : subscription === selection.subscriptionId;
    }
  }
}

// Where the item open stands, where the lists that tell it are read: its subscription where it
// follows one, else its folder where that is there, else every item.
function standingOf(entry: ItemEntry, lists: OpeningLists): Selection | Untold {
  const subscription = followedKnown(entry, lists);
  if (subscription === undefined) {
    return undefined;
  }
  if (subscription !== null) {
    return { kind: "subscription", subscriptionId: subscription };
  }
  if (entry.folder === null) {
    return ALL;
  }
  const folderId = entry.folder;
  const folderThere = lists.folders?.has(folderId);
  if (folderThere === undefined) {
    return undefined;
  }
  return folderThere ? { kind: "folder", folderId } : ALL;
}

// The selection a page opens with: the one remembered, where it is there still and holds the
// item open in the reader, if one is; otherwise where that item stands. A folder or a
// subscription that is there no more holds nothing. Nothing while a list not read yet could
// change it; where the lists read settle it, as they settle every item from the start, it is
// what it is once all three are read.
export function openingSelection(
  remembered: Selection,
  openedId: string | undefined,
  lists: OpeningLists,
): Selection | Untold {
  const there = isThereKnown(remembered, lists);
  const entry =
    openedId === undefined ? undefined : lists.entries?.find((each) => each.id === openedId);
  if (openedId !== undefined && lists.entries === undefined) {
    return remembered.kind === "all" ? ALL : undefined;
  }
  if (entry === undefined) {
    return there === undefined ? undefined : there ? remembered : ALL;
  }
  const held = holdsOpened(remembered, entry, lists);
  if (there === false || held === false) {
    return standingOf(entry, lists);
  }
  return there === true && held === true ? remembered : undefined;
}

// Whether the selection holds the item, whatever its media. The items listed are those out of
// the trash, which the trash's own list holds.
export function holds(
  selection: Selection,
  entry: ItemEntry,
  present: ReadonlySet<string>,
  seen: ReadonlySet<string>,
): boolean {
  switch (selection.kind) {
    case "all":
      return true;
    case "new":
      return isNew(entry, seen);
    case "later":
    case "archive":
      return entry.mark?.kind === selection.kind;
    case "trash":
      return entry.trash !== null;
    case "unfiled":
      return entry.folder === null && followed(entry, present) === undefined;
    case "folder":
      return entry.folder === selection.folderId;
    case "subscription":
      return followed(entry, present) === selection.subscriptionId;
  }
}

// When an item was marked, as a number a list is ordered by.
function markedAt(entry: ItemEntry): number {
  return entry.mark === null ? 0 : Date.parse(entry.mark.marked);
}

// The items the list column lists for a selection and a media, in the order the service gives:
// 稍后读 and 归档 list theirs the one marked last first.
export function listed(
  entries: ItemEntry[],
  selection: Selection,
  media: MediaChoice,
  present: ReadonlySet<string>,
  seen: ReadonlySet<string>,
): ItemEntry[] {
  const held = entries.filter(
    (entry) => isOfMedia(entry, media) && holds(selection, entry, present, seen),
  );
  return selection.kind === "later" || selection.kind === "archive"
    ? held.sort((one, other) => markedAt(other) - markedAt(one))
    : held;
}

// What the sidebar counts and keeps, of the items of a media: how many are new, in all, of
// each subscription, in each folder and of the hand-added items in no folder; how many are
// marked later; and which subscriptions and folders hold any.
export type Tally = {
  fresh: number;
  later: number;
  freshOfSubscription: ReadonlyMap<string, number>;
  freshInFolder: ReadonlyMap<string, number>;
  freshUnfiled: number;
  holdingSubscriptions: ReadonlySet<string>;
  holdingFolders: ReadonlySet<string>;
};

function countOne(counts: Map<string, number>, key: string): void {
  counts.set(key, (counts.get(key) ?? 0) + 1);
}

export function tallied(
  entries: ItemEntry[],
  media: MediaChoice,
  present: ReadonlySet<string>,
  seen: ReadonlySet<string>,
): Tally {
  let fresh = 0;
  let later = 0;
  let freshUnfiled = 0;
  const freshOfSubscription = new Map<string, number>();
  const freshInFolder = new Map<string, number>();
  const holdingSubscriptions = new Set<string>();
  const holdingFolders = new Set<string>();
  for (const entry of entries) {
    if (!isOfMedia(entry, media)) {
      continue;
    }
    const subscription = followed(entry, present);
    const isFresh = isNew(entry, seen);
    if (entry.mark?.kind === "later") {
      later += 1;
    }
    if (subscription !== undefined) {
      holdingSubscriptions.add(subscription);
    }
    if (entry.folder !== null) {
      holdingFolders.add(entry.folder);
    }
    if (isFresh) {
      fresh += 1;
      if (subscription !== undefined) {
        countOne(freshOfSubscription, subscription);
      }
      // A folder counts every new item in it: those of its subscriptions, and those whose
      // subscription was removed, which stay new until they are seen. So does 未分类, of the
      // items a removed subscription in no folder brought.
      if (entry.folder !== null) {
        countOne(freshInFolder, entry.folder);
      } else if (subscription === undefined) {
        freshUnfiled += 1;
      }
    }
  }
  return {
    fresh,
    later,
    freshOfSubscription,
    freshInFolder,
    freshUnfiled,
    holdingSubscriptions,
    holdingFolders,
  };
}

// Folders or subscriptions in the order chosen: by name, or by count of new items, the largest
// first and those of one count by name.
export function ordered<Named>(
  named: Named[],
  name: (each: Named) => string,
  count: (each: Named) => number,
  order: Order,
): Named[] {
  return [...named].sort(
    (one, other) =>
      (order === "new" ? count(other) - count(one) : 0) || byName(name(one), name(other)),
  );
}

// The folders shown, each with the subscriptions shown in it, and the subscriptions shown that are
// in no folder there is, each in the order chosen: as the sidebar's tree stands them, and as the
// subscriptions space lists them. A subscription in a folder that is not shown is not shown
// either.
export type Grouped = {
  branches: { folder: Folder; subscriptions: Subscription[] }[];
  unfiled: Subscription[];
};

export type Showing = {
  folder: (folder: Folder) => boolean;
  subscription: (subscription: Subscription) => boolean;
};

export function grouped(
  folders: Folder[],
  subscriptions: Subscription[],
  tally: Tally,
  order: Order,
  showing: Showing,
): Grouped {
  const known = new Set(folders.map((folder) => folder.id));
  const inFolder = new Map<string | null, Subscription[]>();
  for (const subscription of subscriptions) {
    const folder =
      subscription.folder !== null && known.has(subscription.folder) ? subscription.folder : null;
    inFolder.set(folder, [...(inFolder.get(folder) ?? []), subscription]);
  }
  const orderedSubscriptions = (listed: Subscription[]) =>
    ordered(
      listed.filter(showing.subscription),
      (subscription) => subscription.title,
      (subscription) => tally.freshOfSubscription.get(subscription.id) ?? 0,
      order,
    );
  return {
    branches: ordered(
      folders.filter(showing.folder),
      (folder) => folder.name,
      (folder) => tally.freshInFolder.get(folder.id) ?? 0,
      order,
    ).map((folder) => ({
      folder,
      subscriptions: orderedSubscriptions(inFolder.get(folder.id) ?? []),
    })),
    unfiled: orderedSubscriptions(inFolder.get(null) ?? []),
  };
}

// What the list column's head calls the selection: a subscription's panel names it below.
export function selectionName(
  selection: Selection,
  folders: ReadonlyMap<string, Folder>,
  say: Say,
): string {
  switch (selection.kind) {
    case "folder":
      return folders.get(selection.folderId)?.name ?? say(FOLDER);
    case "subscription":
      return say(SUBSCRIPTION);
    default:
      return say(FIXED_NAMES[selection.kind]);
  }
}
