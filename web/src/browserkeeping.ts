// What the browser keeps for the app, each thing under a name of its own, and whose each is. The
// device's own choices stay for whoever uses the browser next; the rest is the account's, and is
// forgotten as an account signs in or out and as the page loads again for a session that ended
// (account.ts), so that the next person at the browser starts from nothing of the last one. A
// thing is kept for the browser, in all its windows and over a restart, or for the tab alone,
// until it closes. Every key carries the app's prefix, by which the forgetting knows what is the
// app's. This module alone names the browser's storage (tests/test_web_storage.py), so that
// nothing is kept under another key, and nothing of the device's is kept but under a name listed
// here as the device's.

const PREFIX = "infonium.";

// The device's: the interface's language, the language a source is shown in, whether the sidebar
// and the column beside the reader are folded, and how large the pages and the text are shown.
const DEVICE_NAMES = [
  "interfaceLanguage",
  "setting",
  "sidebar",
  "sideColumn",
  "zoom.pages",
  "zoom.text",
] as const;
// The account's, for the browser: what the sidebar shows, in what order, and its folders folded;
// whether the reading space's lists show titles or flashes; the scope the sidebar of the notes
// space and of the subscriptions space selects; the digest style chosen last and the custom
// style's instructions written last; the preferences the service last answered, for the other
// windows, and the models this browser chose before the service kept them; and whom all this is
// kept for.
const ACCOUNT_NAMES = [
  "selection",
  "media",
  "listView",
  "sidebarOrder",
  "foldedFolders",
  "notesScope",
  "subscriptionsScope",
  "digestStyle",
  "customInstructions",
  "preferences",
  "translationModel",
  "answeringModel",
  "keptFor",
] as const;
// The account's, for the tab: the note open in it, the note an excerpt was put into last, the
// address each space was at last, and the settings page on the phone, and the space shown last,
// that the page was loaded again because the session ended, and whom all this is kept for.
const TAB_NAMES = [
  "openNote",
  "lastNoted",
  "readAddress",
  "notesAddress",
  "subscriptionsAddress",
  "settingsAddress",
  "lastSpace",
  "sessionEnded",
  "tabKeptFor",
] as const;

export type KeptName = (typeof DEVICE_NAMES | typeof ACCOUNT_NAMES | typeof TAB_NAMES)[number];

// What a page whose session has ended still reads, keeps and forgets: the device's things, and the
// mark that the page was loaded again because the session ended, which the entrance reads.
const AFTER_THE_END = new Set<KeptName>([...DEVICE_NAMES, "sessionEnded"]);
// Whether the page still reads, keeps and forgets the account's things, for the browser and for the
// tab: not once its session has ended, or the page is being loaded again (account.ts). What it kept
// from then on, as a press in the sidebar of a page held for a note's text, would be read as theirs
// by an account signed in meanwhile in another window, or after the tab loads again; what it forgot
// would be that account's; and what it read could be that account's.
let keepingForAccount = true;

const DEVICE_KEYS = new Set<string>(DEVICE_NAMES.map((name) => PREFIX + name));
const TAB = new Set<KeptName>(TAB_NAMES);
// What is kept for one person, where accounts are off.
const ONE_PERSON = "one person";

// One thing the browser keeps: the key it is kept under, as the event that tells a window of a
// change another made names it, and what is kept, none until something is.
export type Kept = {
  readonly key: string;
  read(): string | null;
  keep(value: string): void;
  forget(): void;
};

export function kept(name: KeptName): Kept {
  const key = PREFIX + name;
  const storage = () => (TAB.has(name) ? sessionStorage : localStorage);
  const held = () => keepingForAccount || AFTER_THE_END.has(name);
  return {
    key,
    read: () => (held() ? storage().getItem(key) : null),
    keep: (value) => {
      if (held()) {
        storage().setItem(key, value);
      }
    },
    forget: () => {
      if (held()) {
        storage().removeItem(key);
      }
    },
  };
}

// Forgets every key of the app's in the storages given but the device's, those of earlier versions
// of the app too.
function forgetIn(storages: Storage[]): void {
  for (const storage of storages) {
    const keys = Array.from({ length: storage.length }, (_, index) => storage.key(index));
    for (const key of keys) {
      if (key !== null && key.startsWith(PREFIX) && !DEVICE_KEYS.has(key)) {
        storage.removeItem(key);
      }
    }
  }
}

// From now on the page reads, keeps and forgets nothing of the account's, for the browser or for
// the tab; the device's own choices it still does, and what account.ts forgets as the page is left
// is forgotten all the same.
export function stopKeepingForAccount(): void {
  keepingForAccount = false;
}

// Forgets what the browser keeps of the account, for the browser and for the tab.
export function forgetAccount(): void {
  forgetIn([localStorage, sessionStorage]);
}

// Whom what the browser keeps is kept for: one person, where accounts are off, or an account.
export type Keeper = { kind: "one person" } | { kind: "account"; name: string };

// Whom what the browser keeps is kept for, and what the tab keeps: a tab restored, or discarded
// and opened again, after another account signed in elsewhere in the browser holds what it kept
// for the account before.
const BROWSER_KEPT_FOR = kept("keptFor");
const TAB_KEPT_FOR = kept("tabKeptFor");
const KEPT_FOR = [BROWSER_KEPT_FOR, TAB_KEPT_FOR];

function keptForOf(keeper: Keeper | undefined): string | undefined {
  if (keeper === undefined) {
    return undefined;
  }
  return keeper.kind === "one person" ? ONE_PERSON : `account ${keeper.name}`;
}

// Whether what the browser keeps was last kept for one person, and what the tab keeps too, if it
// keeps anything.
export function keptForOnePerson(): boolean {
  return (
    BROWSER_KEPT_FOR.read() === ONE_PERSON && (TAB_KEPT_FOR.read() ?? ONE_PERSON) === ONE_PERSON
  );
}

// Notes whom the browser and the tab keep what they keep for, none while no one is signed in,
// having forgotten what either kept for another. What a browser kept before there were accounts,
// for no one named, was one person's, and stays.
export function keepFor(keeper: Keeper | undefined): void {
  const now = keptForOf(keeper);
  if (KEPT_FOR.some((record) => (record.read() ?? now) !== now)) {
    forgetAccount();
  }
  for (const record of KEPT_FOR) {
    if (now === undefined) {
      record.forget();
    } else {
      record.keep(now);
    }
  }
}

// Forgets, as a page drawn for the keeper given is left, what the tab keeps, and what the browser
// keeps unless another window has kept it since for another: an account signed in there goes on
// with what its window keeps. Whom the browser keeps for is read as it stands, as the page reads
// nothing of the account's once it has stopped keeping for it.
export function forgetFor(keeper: Keeper | undefined): void {
  const now = localStorage.getItem(BROWSER_KEPT_FOR.key);
  const another = now !== null && now !== keptForOf(keeper);
  forgetIn(another ? [sessionStorage] : [localStorage, sessionStorage]);
}
