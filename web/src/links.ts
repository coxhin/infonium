import { useSyncExternalStore } from "react";
import type { Selection } from "./sidebarselection";

// The addresses of the app, each read into the page it opens and the place there, and each place
// written back as the app writes it (docs/reference.md, "Spaces and addresses"). An address the
// app does not write, as an empty one, opens the reading space with nothing open. Ids are written
// in lowercase hexadecimal, which no word of an address is: an item's and a subscription's are 64
// digits long, a note's and a folder's 32, and any length is read.

// What an address entered is read as, where it names no scheme, as the service reads it.
const WEB_SCHEMES = ["http:", "https:"];
const ASSUMED_SCHEME = "https://";
const NAMED_SCHEME = /^[a-z][a-z0-9+.-]*:/i;

// The web address an address entered reads as, where it is one: one without a scheme is read
// over HTTPS, as the service reads it.
export function webAddress(entered: string): string | null {
  const named = NAMED_SCHEME.test(entered) ? entered : `${ASSUMED_SCHEME}${entered}`;
  try {
    const parsed = new URL(named);
    return WEB_SCHEMES.includes(parsed.protocol) && parsed.hostname !== "" ? named : null;
  } catch {
    return null;
  }
}

// The spaces, each of which fills the window right of the sidebar.
export type Space = "read" | "notes" | "subscriptions";
export const SPACES: readonly Space[] = ["read", "notes", "subscriptions"];

// What the sidebar of the notes space selects: every note, the pinned ones, the recent ones, those
// citing an item in a folder, those citing an item in none, and those citing nothing.
export type NotesScope =
  | { kind: "all" }
  | { kind: "pinned" }
  | { kind: "recent" }
  | { kind: "unfiled" }
  | { kind: "uncited" }
  | { kind: "folder"; folderId: string };

// What the sidebar of the subscriptions space selects: every subscription, those whose last check
// failed, the paused ones, those in a folder, and those in none.
export type SubscriptionsScope =
  | { kind: "all" }
  | { kind: "failed" }
  | { kind: "paused" }
  | { kind: "unfiled" }
  | { kind: "folder"; folderId: string };

// The groups of the settings page, each of which an address can bring into view.
export const SETTINGS_GROUPS = ["interface", "reading", "models", "account", "plugins", "invites"] as const;
export type SettingsGroup = (typeof SETTINGS_GROUPS)[number];

// Where the reading space stands: nothing open, under the scope it keeps; a scope, with nothing
// open; a subscription's new items alone, the subscription selected; or an item open, under the
// scope it keeps.
export type ReadPlace =
  | { kind: "none" }
  | { kind: "scope"; scope: Selection }
  | { kind: "fresh"; subscriptionId: string }
  | { kind: "item"; itemId: string; revision: number | undefined };

// Where the notes space stands: at its own address, which names no scope; a scope, with nothing
// open; or a note open, under the scope it keeps. A computer shows the space at its own address
// under 全部笔记, as it shows the scope of every note; a phone shows it as the tab's first layer,
// the scopes to choose from, and the scope of every note as a list of its own (spaces.ts).
export type NotesPlace =
  | { kind: "none" }
  | { kind: "scope"; scope: NotesScope }
  | { kind: "note"; noteId: string };

// Where the subscriptions space stands, as the notes space does: at its own address, a scope, or a
// subscription's panel open, under the scope it keeps.
export type SubscriptionsPlace =
  | { kind: "none" }
  | { kind: "scope"; scope: SubscriptionsScope }
  | { kind: "subscription"; subscriptionId: string };

// What an address opens: a place in one of the spaces, or the settings page, which is in none,
// at the group it names, if any.
export type Address =
  | { page: "read"; place: ReadPlace }
  | { page: "notes"; place: NotesPlace }
  | { page: "subscriptions"; place: SubscriptionsPlace }
  | { page: "settings"; group: SettingsGroup | undefined };

// The address of a place in a space.
export type SpaceAddress = Exclude<Address, { page: "settings" }>;

export const NOTHING_OPEN: SpaceAddress = { page: "read", place: { kind: "none" } };
// The link of the reading space with nothing open, which the empty address opens too.
export const READ_LINK = "#/read";
// The link of the settings page, at its top.
export const SETTINGS_LINK = "#/settings";

const ID = /^[0-9a-f]+$/;
const REVISION = /^[1-9][0-9]*$/;
const ITEMS = "items";
const READ = "read";
const NOTES = "notes";
const SUBSCRIPTIONS = "subscriptions";
const SETTINGS = "settings";
const FOLDERS = "folders";
const REVISIONS = "revisions";
const NEW = "new";
const ALL = "all";
const READ_WORDS = [ALL, "new", "later", "unfiled", "archive", "trash"] as const;
const NOTES_WORDS = ["pinned", "recent", "unfiled", "uncited"] as const;
const SUBSCRIPTIONS_WORDS = ["failed", "paused", "unfiled"] as const;

function isId(part: string | undefined): part is string {
  return part !== undefined && ID.test(part);
}

function oneOf<Word extends string>(words: readonly Word[], part: string): Word | undefined {
  return words.find((word) => word === part);
}

function itemPlace(parts: string[]): ReadPlace | undefined {
  const [itemId, revisions, revision, ...rest] = parts;
  if (!isId(itemId) || rest.length > 0) {
    return undefined;
  }
  if (revisions === undefined) {
    return { kind: "item", itemId, revision: undefined };
  }
  return revisions === REVISIONS && revision !== undefined && REVISION.test(revision)
    ? { kind: "item", itemId, revision: Number(revision) }
    : undefined;
}

function readPlace(parts: string[]): ReadPlace | undefined {
  const [first, id, last, ...rest] = parts;
  if (first === undefined) {
    return { kind: "none" };
  }
  if (rest.length > 0) {
    return undefined;
  }
  const word = oneOf(READ_WORDS, first);
  if (word !== undefined) {
    return id === undefined ? { kind: "scope", scope: { kind: word } } : undefined;
  }
  if (first === FOLDERS && isId(id) && last === undefined) {
    return { kind: "scope", scope: { kind: "folder", folderId: id } };
  }
  if (first === SUBSCRIPTIONS && isId(id)) {
    if (last === undefined) {
      return { kind: "scope", scope: { kind: "subscription", subscriptionId: id } };
    }
    return last === NEW ? { kind: "fresh", subscriptionId: id } : undefined;
  }
  return undefined;
}

// The places of the notes space and of the subscriptions space are written alike: the space's own
// address, a scope as a word or a folder, its every-one scope as `all`, and what is open by its id.
type ScopeOf<Word extends string> = { kind: "all" | Word } | { kind: "folder"; folderId: string };

function placeOf<Word extends string, Opened>(
  parts: string[],
  words: readonly Word[],
  opened: (id: string) => Opened,
): { kind: "none" } | { kind: "scope"; scope: ScopeOf<Word> } | Opened | undefined {
  const [first, id, ...rest] = parts;
  if (rest.length > 0) {
    return undefined;
  }
  if (first === undefined) {
    return { kind: "none" };
  }
  const word = oneOf([ALL, ...words], first);
  if (word !== undefined) {
    return id === undefined ? { kind: "scope", scope: { kind: word } } : undefined;
  }
  if (first === FOLDERS) {
    return isId(id) ? { kind: "scope", scope: { kind: "folder", folderId: id } } : undefined;
  }
  return isId(first) && id === undefined ? opened(first) : undefined;
}

function knownAddress(link: string): Address | undefined {
  if (!link.startsWith("#/")) {
    return undefined;
  }
  const [head, ...parts] = link.slice(2).split("/");
  switch (head) {
    case ITEMS: {
      const place = itemPlace(parts);
      return place === undefined ? undefined : { page: "read", place };
    }
    case READ: {
      const place = readPlace(parts);
      return place === undefined ? undefined : { page: "read", place };
    }
    case NOTES: {
      const place = placeOf(parts, NOTES_WORDS, (noteId) => ({ kind: "note", noteId }) as const);
      return place === undefined ? undefined : { page: "notes", place };
    }
    case SUBSCRIPTIONS: {
      const place = placeOf(
        parts,
        SUBSCRIPTIONS_WORDS,
        (subscriptionId) => ({ kind: "subscription", subscriptionId }) as const,
      );
      return place === undefined ? undefined : { page: "subscriptions", place };
    }
    case SETTINGS: {
      const [group, ...rest] = parts;
      if (group === undefined) {
        return { page: "settings", group: undefined };
      }
      const named = oneOf(SETTINGS_GROUPS, group);
      return named === undefined || rest.length > 0
        ? undefined
        : { page: "settings", group: named };
    }
    default:
      return undefined;
  }
}

// What an address opens; one the app does not write opens the reading space with nothing open.
export function addressOf(link: string): Address {
  return knownAddress(link) ?? NOTHING_OPEN;
}

export function itemLink(itemId: string): string {
  return `#/${ITEMS}/${itemId}`;
}

export function revisionLink(itemId: string, revision: number): string {
  return `${itemLink(itemId)}/${REVISIONS}/${revision}`;
}

function readScopeLink(scope: Selection): string {
  switch (scope.kind) {
    case "folder":
      return `#/${READ}/${FOLDERS}/${scope.folderId}`;
    case "subscription":
      return `#/${READ}/${SUBSCRIPTIONS}/${scope.subscriptionId}`;
    default:
      return `#/${READ}/${scope.kind}`;
  }
}

function spacePlaceLink(space: string, place: NotesPlace | SubscriptionsPlace): string {
  switch (place.kind) {
    case "none":
      return `#/${space}`;
    case "scope":
      return place.scope.kind === "folder"
        ? `#/${space}/${FOLDERS}/${place.scope.folderId}`
        : `#/${space}/${place.scope.kind}`;
    case "note":
      return `#/${space}/${place.noteId}`;
    case "subscription":
      return `#/${space}/${place.subscriptionId}`;
  }
}

function readLink(place: ReadPlace): string {
  switch (place.kind) {
    case "none":
      return READ_LINK;
    case "scope":
      return readScopeLink(place.scope);
    case "fresh": {
      const scope = readScopeLink({ kind: "subscription", subscriptionId: place.subscriptionId });
      return `${scope}/${NEW}`;
    }
    case "item":
      return place.revision === undefined
        ? itemLink(place.itemId)
        : revisionLink(place.itemId, place.revision);
  }
}

// The address that opens a page and a place, as the app writes it.
export function addressLink(address: Address): string {
  switch (address.page) {
    case "read":
      return readLink(address.place);
    case "notes":
      return spacePlaceLink(NOTES, address.place);
    case "subscriptions":
      return spacePlaceLink(SUBSCRIPTIONS, address.place);
    case "settings":
      return address.group === undefined ? SETTINGS_LINK : `${SETTINGS_LINK}/${address.group}`;
  }
}

// The link of the settings page at a group, which it brings into view.
export function settingsLink(group: SettingsGroup): string {
  return addressLink({ page: "settings", group });
}

export function noteLink(noteId: string): string {
  return addressLink({ page: "notes", place: { kind: "note", noteId } });
}

export function subscriptionLink(subscriptionId: string): string {
  return addressLink({ page: "subscriptions", place: { kind: "subscription", subscriptionId } });
}

// The address of a scope of a space, with nothing open in it.
export function readScopeAddress(scope: Selection): SpaceAddress {
  return { page: "read", place: { kind: "scope", scope } };
}

export function notesScopeAddress(scope: NotesScope): SpaceAddress {
  return { page: "notes", place: { kind: "scope", scope } };
}

export function subscriptionsScopeAddress(scope: SubscriptionsScope): SpaceAddress {
  return { page: "subscriptions", place: { kind: "scope", scope } };
}

// What a link opens of an item: the document it holds now or, where the link names one, an
// earlier revision of it.
export type Linked = { itemId: string; revision: number | undefined };

export function linkedItem(link: string): Linked | undefined {
  const address = knownAddress(link);
  return address?.page === "read" && address.place.kind === "item"
    ? { itemId: address.place.itemId, revision: address.place.revision }
    : undefined;
}

// The link that opens what a link names, written as the app writes it.
export function linkOf(linked: Linked): string {
  return addressLink({ page: "read", place: { kind: "item", ...linked } });
}

// The address the window is at, read once for each link it comes to.
let readLinkNow: string | undefined;
let readAddressNow: Address = NOTHING_OPEN;

function currentAddress(): Address {
  if (location.hash !== readLinkNow) {
    readLinkNow = location.hash;
    readAddressNow = addressOf(readLinkNow);
  }
  return readAddressNow;
}

// The address the app is drawn at: the one the window was at when it last told of a change. The
// window's own address moves as a link is followed, before it tells of it, and a part drawn
// between the two would otherwise be drawn at another address than the rest of the app; so every
// part drawn in one pass is drawn at this one. It is taken again each time the window tells,
// before any part hears of it, and before the places of the spaces are noted (spaces.ts), as
// that module reads this one first. Node, which reads this module for its tests, has no window.
let heard: Address | undefined;
if (typeof window !== "undefined") {
  heard = currentAddress();
  addEventListener("hashchange", () => {
    heard = currentAddress();
  });
}

function heardAddress(): Address {
  return heard ?? currentAddress();
}

function onLinkChange(notify: () => void): () => void {
  addEventListener("hashchange", notify);
  return () => removeEventListener("hashchange", notify);
}

// What the address the app is drawn at opens.
export function useAddress(): Address {
  return useSyncExternalStore(onLinkChange, heardAddress);
}

// What the address the window is at now opens, for what acts on it, which may be ahead of the
// address the app is drawn at.
export function addressNow(): Address {
  return currentAddress();
}

function linkOfAddress(address: Address): string {
  if (address.page === "settings") {
    return SETTINGS_LINK;
  }
  return address.page === "read" && address.place.kind === "item" ? readLink(address.place) : "";
}

// The link the app is drawn at, as the app writes it, where it opens an item or the settings page;
// empty where it opens neither.
export function useLink(): string {
  return useSyncExternalStore(onLinkChange, () => linkOfAddress(heardAddress()));
}

// The link the window is at now, read once.
export function linkNow(): string {
  return linkOfAddress(currentAddress());
}
