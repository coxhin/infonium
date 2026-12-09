import { useCallback, useEffect, useState } from "react";
import { kept, type Kept } from "./browserkeeping";
import {
  addressLink,
  addressOf,
  notesScopeAddress,
  subscriptionsScopeAddress,
  type NotesScope,
  type SubscriptionsScope,
} from "./links";
import {
  ALL,
  MEDIA_CHOICES,
  keyOf,
  selectionOfKey,
  type MediaChoice,
  type Order,
  type Selection,
} from "./sidebarselection";

// What the browser remembers of the panes: of the sidebar the selection, the media, the order, the
// folders folded and whether it is folded, whether the lists of the reading space show titles or
// flashes, the scope of the notes space and of the subscriptions space, and whether the column
// beside the reader is folded. Each is read once, when the app
// opens, and kept again whenever it changes. The windows of one browser share what it keeps: a
// window opened or loaded again starts from the choices made last in any of them, while a window
// that stays open is not moved by a choice made in another.
const SELECTION = kept("selection");
const NOTES_SCOPE = kept("notesScope");
const SUBSCRIPTIONS_SCOPE = kept("subscriptionsScope");
const MEDIA = kept("media");
const LIST_VIEW = kept("listView");
const ORDER = kept("sidebarOrder");
const FOLDED_FOLDERS = kept("foldedFolders");
// Whether the panes are folded is the device's, and stays when an account signs out.
const SIDEBAR = kept("sidebar");
const SIDE_COLUMN = kept("sideColumn");

const ORDERS: Order[] = ["name", "new"];

// What the lists of the reading space show of each item read in: its title and where it came from
// alone, or its flash under them as well.
export type ListView = "titles" | "flashes";
const LIST_VIEWS: ListView[] = ["titles", "flashes"];

// Whether the reader folded the sidebar, or the column beside the reader, or unfolded it; none
// until they choose, when the width of the window decides.
export type Folding = "folded" | "unfolded" | undefined;
const FOLDINGS: Folding[] = ["folded", "unfolded"];

function keepIn<Value>(
  remembered: Kept,
  write: (value: Value) => string | undefined,
  chosen: Value,
): void {
  const written = write(chosen);
  if (written === undefined) {
    remembered.forget();
  } else {
    remembered.keep(written);
  }
}

// A value the browser remembers. One named where the app opens, as by its address, is chosen as
// it opens, in place of the one remembered, and kept once it is drawn: nothing is written to the
// browser while the app is drawn, which React may do more than once, or not use.
function useRemembered<Value>(
  remembered: Kept,
  read: (stored: string | null) => Value,
  write: (value: Value) => string | undefined,
  named?: Value,
): [Value, (value: Value) => void] {
  const [value, setValue] = useState(() => named ?? read(remembered.read()));
  useEffect(() => {
    if (named !== undefined) {
      keepIn(remembered, write, named);
    }
  }, []);
  const keep = useCallback(
    (chosen: Value) => {
      setValue(chosen);
      keepIn(remembered, write, chosen);
    },
    [remembered],
  );
  return [value, keep];
}

function oneOf<Value extends string | undefined>(
  choices: readonly Value[],
  fallback: Value,
): (stored: string | null) => Value {
  return (stored) => choices.find((choice) => choice === stored) ?? fallback;
}

function foldedOf(stored: string | null): ReadonlySet<string> {
  try {
    const read: unknown = JSON.parse(stored ?? "[]");
    return new Set(
      Array.isArray(read) ? read.filter((id): id is string => typeof id === "string") : [],
    );
  } catch {
    // A value another version of the app kept, or one changed by hand, folds nothing.
    return new Set();
  }
}

export function useRememberedSelection(
  named?: Selection,
): [Selection, (selection: Selection) => void] {
  return useRemembered(SELECTION, (stored) => selectionOfKey(stored ?? "") ?? ALL, keyOf, named);
}

// The scope of the notes space and of the subscriptions space are kept as their addresses.
function notesScopeOf(stored: string | null): NotesScope {
  const address = addressOf(stored ?? "");
  return address.page === "notes" && address.place.kind === "scope"
    ? address.place.scope
    : { kind: "all" };
}

function subscriptionsScopeOf(stored: string | null): SubscriptionsScope {
  const address = addressOf(stored ?? "");
  return address.page === "subscriptions" && address.place.kind === "scope"
    ? address.place.scope
    : { kind: "all" };
}

export function useRememberedNotesScope(
  named?: NotesScope,
): [NotesScope, (scope: NotesScope) => void] {
  return useRemembered(
    NOTES_SCOPE,
    notesScopeOf,
    (scope) => addressLink(notesScopeAddress(scope)),
    named,
  );
}

export function useRememberedSubscriptionsScope(
  named?: SubscriptionsScope,
): [SubscriptionsScope, (scope: SubscriptionsScope) => void] {
  return useRemembered(
    SUBSCRIPTIONS_SCOPE,
    subscriptionsScopeOf,
    (scope) => addressLink(subscriptionsScopeAddress(scope)),
    named,
  );
}

export function useRememberedMedia(): [MediaChoice, (media: MediaChoice) => void] {
  return useRemembered(MEDIA, oneOf(MEDIA_CHOICES, "any"), (media) => media);
}

export function useRememberedListView(): [ListView, (view: ListView) => void] {
  return useRemembered(LIST_VIEW, oneOf(LIST_VIEWS, "titles"), (view) => view);
}

export function useRememberedOrder(): [Order, (order: Order) => void] {
  return useRemembered(ORDER, oneOf(ORDERS, "name"), (order) => order);
}

export function useFoldedFolders(): [ReadonlySet<string>, (folded: ReadonlySet<string>) => void] {
  return useRemembered(FOLDED_FOLDERS, foldedOf, (folded) => JSON.stringify([...folded]));
}

export function useRememberedFolding(): [Folding, (folding: Folding) => void] {
  return useRemembered(SIDEBAR, oneOf(FOLDINGS, undefined), (folding) => folding);
}

export function useRememberedSideFolding(): [Folding, (folding: Folding) => void] {
  return useRemembered(SIDE_COLUMN, oneOf(FOLDINGS, undefined), (folding) => folding);
}
