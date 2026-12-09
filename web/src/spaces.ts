import { useSyncExternalStore } from "react";
import { kept } from "./browserkeeping";
import type { Folder, ItemEntry, Subscription } from "./client";
import type { Placer } from "./folders";
import {
  SETTINGS_LINK,
  SPACES,
  addressLink,
  addressNow,
  addressOf,
  type Address,
  type NotesPlace,
  type NotesScope,
  type ReadPlace,
  type Space,
  type SpaceAddress,
  type SubscriptionsPlace,
  type SubscriptionsScope,
} from "./links";
import type { Watched } from "./loading";
import type { Tally } from "./sidebarselection";
import { hashNow, replaceAddress, unaddressedNow } from "./stepping";
import { isOneColumn } from "./windowwidth";

// The spaces: which one the window shows, where each stands, and what the shell gives each.
//
// A space stands at the address the window is at while it is shown, and at the address it was at
// last while another space or the settings page is: what the switch at the top of the sidebar
// leads back to, and on the phone the space's tab. That address is kept for the tab, so that the
// switch leads there after a reload too, and so is the space shown last, which the settings page
// leads back to, and the address of the settings page, where the phone's 设置 leads; the scope of
// each space is kept for the browser (remembered.ts).

// What the window shows: one of the spaces, or the settings page, which is in none.
export type Page = Address["page"];

// The space the window shows for an address, none for the settings page.
export function spaceShown(address: Address): Space | undefined {
  return address.page === "settings" ? undefined : address.page;
}

// How a place changes the address: a step of its own in the history, or in place of the address
// the space is at, as a scope chosen does where the address names a scope.
export type Step = "push" | "replace";

// The place each space was at last in this tab, none for one never shown in it.
export type Places = {
  readonly read: ReadPlace | undefined;
  readonly notes: NotesPlace | undefined;
  readonly subscriptions: SubscriptionsPlace | undefined;
};

const KEPT = {
  read: kept("readAddress"),
  notes: kept("notesAddress"),
  subscriptions: kept("subscriptionsAddress"),
};
const KEPT_LAST_SPACE = kept("lastSpace");
const KEPT_SETTINGS = kept("settingsAddress");
const listeners = new Set<() => void>();
const NONE_KEPT: Places = { read: undefined, notes: undefined, subscriptions: undefined };
let places: Places = NONE_KEPT;
// Whether the library is drawn, which reads and keeps what the tab kept for whom it is drawn for.
let keeping = false;
// The space shown last, the reading space where none was.
let lastSpace: Space = spaceShown(addressNow()) ?? "read";
// The link the settings page was at last in this tab, its top where it was not shown.
let settingsLink = SETTINGS_LINK;

function tell(): void {
  listeners.forEach((notify) => notify());
}

function onChange(notify: () => void): () => void {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

function keptAddress(space: Space): Address | undefined {
  const link = KEPT[space].read();
  return link === null ? undefined : addressOf(link);
}

function withPlace(kept: Places, address: SpaceAddress): Places {
  switch (address.page) {
    case "read":
      return { ...kept, read: address.place };
    case "notes":
      return { ...kept, notes: address.place };
    case "subscriptions":
      return { ...kept, subscriptions: address.place };
  }
}

// The address of the place a space was at last, if it was kept.
function addressKept(kept: Places, space: Space): SpaceAddress | undefined {
  switch (space) {
    case "read":
      return kept.read && { page: "read", place: kept.read };
    case "notes":
      return kept.notes && { page: "notes", place: kept.notes };
    case "subscriptions":
      return kept.subscriptions && { page: "subscriptions", place: kept.subscriptions };
  }
}

function keepPlace(address: SpaceAddress): void {
  const before = addressKept(places, address.page);
  const link = addressLink(address);
  if (before !== undefined && addressLink(before) === link) {
    return;
  }
  places = withPlace(places, address);
  if (keeping) {
    KEPT[address.page].keep(link);
  }
  tell();
}

function noteWindow(): void {
  const address = addressNow();
  if (address.page === "settings") {
    const link = addressLink(address);
    if (link !== settingsLink) {
      settingsLink = link;
      if (keeping) {
        KEPT_SETTINGS.keep(link);
      }
      tell();
    }
    return;
  }
  keepPlace(address);
  if (address.page !== lastSpace) {
    lastSpace = address.page;
    KEPT_LAST_SPACE.keep(lastSpace);
    tell();
  }
}

// The window's address is noted as it changes, before the app draws the place it opens.
addEventListener("hashchange", () => {
  if (keeping) {
    noteWindow();
  }
});

// Reads the places the tab kept, as a library is drawn: only then is it known whom the page is
// for, and what the tab kept for another account forgotten (browserkeeping.ts).
export function readKeptPlaces(): void {
  places = NONE_KEPT;
  for (const space of SPACES) {
    const address = keptAddress(space);
    if (address?.page === space) {
      places = withPlace(places, address);
    }
  }
  const last = KEPT_LAST_SPACE.read();
  lastSpace = SPACES.find((space) => space === last) ?? "read";
  const settings = addressOf(KEPT_SETTINGS.read() ?? "");
  settingsLink = settings.page === "settings" ? addressLink(settings) : SETTINGS_LINK;
  keeping = true;
  noteWindow();
}

// The address each space was at last in this tab, if it was shown in it or kept from before.
export function useKeptPlaces(): Places {
  return useSyncExternalStore(onChange, () => places);
}

// The space shown last in this tab, which the settings page leads back to: the one on show, while
// a space is.
export function useLastSpace(): Space {
  return useSyncExternalStore(onChange, () => lastSpace);
}

// The link of the settings page where it was last in this tab, which the phone's 设置 leads to.
export function useKeptSettings(): string {
  return useSyncExternalStore(onChange, () => settingsLink);
}

// Where the reading space stands: where the window is, while it is at the reading space; else
// where the space was last, if it was shown in this tab; else nothing open.
export function readingPlace(window: Address, kept: Places): ReadPlace {
  return window.page === "read" ? window.place : (kept.read ?? { kind: "none" });
}

// Where the notes space stands, as the reading space does, or where it was never shown, at its
// scope with nothing open, or on the phone at its own address, the tab's first layer.
export function notesPlace(window: Address, kept: Places, scope: NotesScope): NotesPlace {
  return window.page === "notes"
    ? window.place
    : (kept.notes ?? (isOneColumn() ? { kind: "none" } : notesListAddress(scope).place));
}

// Where the subscriptions space stands, as the notes space does.
export function subscriptionsPlace(
  window: Address,
  kept: Places,
  scope: SubscriptionsScope,
): SubscriptionsPlace {
  return window.page === "subscriptions"
    ? window.place
    : (kept.subscriptions ??
        (isOneColumn() ? { kind: "none" } : subscriptionsListAddress(scope).place));
}

// The address of a scope of the notes space with nothing open: on a computer, which shows the space
// at its own address under 全部笔记, that address for 全部笔记; on the phone, where the space's
// own address is the tab's first layer, the scope's own.
export function notesListAddress(scope: NotesScope): Extract<SpaceAddress, { page: "notes" }> {
  return {
    page: "notes",
    place: scope.kind === "all" && !isOneColumn() ? { kind: "none" } : { kind: "scope", scope },
  };
}

// The same, of the subscriptions space.
export function subscriptionsListAddress(
  scope: SubscriptionsScope,
): Extract<SpaceAddress, { page: "subscriptions" }> {
  return {
    page: "subscriptions",
    place: scope.kind === "all" && !isOneColumn() ? { kind: "none" } : { kind: "scope", scope },
  };
}

// Where the reading space stands now, for what changes its place from within it.
export function readingPlaceNow(): ReadPlace {
  return readingPlace(addressNow(), places);
}

// Moves a space to another place: the window, where it is at that space, by a step of its own or
// in place of the address it is at; else the place the space is kept at, for when it is shown. A
// step of the phone's without an address of its own, as the import that opened an item, gives way
// to the place it moves to, in its place.
export function moveSpace(address: SpaceAddress, step: Step): void {
  const link = addressLink(address);
  if (addressNow().page !== address.page) {
    keepPlace(address);
  } else if (step === "push" && unaddressedNow() === undefined) {
    if (hashNow() !== link) {
      location.hash = link;
    }
  } else {
    replaceAddress(link);
  }
}

// What the spaces share, read once above them and kept while they switch: no space reads any of it
// again as it is shown.
export type Shared = {
  // The library's items, read every minute while none is being read, and at once by readNow, as
  // after a change a space made.
  entries: Watched<ItemEntry[]>;
  // The items told as seen from this page, which the list of items may not show yet.
  seen: ReadonlySet<string>;
  // The subscriptions, each with the folder it is in, its check and how it follows its feed.
  subscriptions: Watched<Subscription[]>;
  // The folders.
  folders: Watched<Folder[]>;
  // The ids of the subscriptions there are, by which an item's subscription is known as present.
  present: ReadonlySet<string>;
  // The counts of new items in all, of each subscription and in each folder, of the media the
  // reading space's sidebar has chosen.
  tally: Tally;
  // What moves subscriptions and items into and out of folders and makes a folder; a refusal
  // reads the lists again and fails with why.
  placer: Placer;
  // Tells that a subscription left, removed in this page or noticed gone: it is taken from the
  // list, the items are read again, and the reading space, where it had it selected, selects the
  // folder it was in. Told once however often.
  left: (subscriptionId: string) => void;
};

// What every space's own component and its part of the sidebar are given about their space.
export type SpaceState<Scope> = {
  // Whether the space is on screen. A space is drawn the first time it is shown and stays drawn
  // while another is, its state, its scroll and its effects kept; hidden, it is out of sight and
  // out of reach of the keyboard and the pointer.
  shown: boolean;
  // The scope its sidebar has selected, which the browser keeps.
  scope: Scope;
  // Selects a scope, as a press in its sidebar: kept for the browser; where the address names a
  // scope, the address of the new one takes its place, and where it names something open, it
  // stays; the sidebar laid over the page closes.
  select: (scope: Scope) => void;
};

export type NotesState = SpaceState<NotesScope> & {
  // The note the address opens, if any.
  open: string | undefined;
};

export type SubscriptionsState = SpaceState<SubscriptionsScope> & {
  // The subscription the address opens the panel of, if any.
  open: string | undefined;
};
