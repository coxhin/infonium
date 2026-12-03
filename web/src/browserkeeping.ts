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
// the digest style chosen last and the custom style's instructions written last; the preferences
// the service last answered, for the other windows, and the models this browser chose before the
// service kept them; and whom all this is kept for.
const ACCOUNT_NAMES = [
  "selection",
  "media",
  "sidebarOrder",
  "foldedFolders",
  "digestStyle",
  "customInstructions",
  "preferences",
  "translationModel",
  "answeringModel",
  "keptFor",
] as const;
// The account's, for the tab: the note open in it, the note an excerpt was put into last, and that
// the page was loaded again because the session ended.
const TAB_NAMES = ["openNote", "lastNoted", "sessionEnded"] as const;

export type KeptName = (typeof DEVICE_NAMES | typeof ACCOUNT_NAMES | typeof TAB_NAMES)[number];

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
  return {
    key,
    read: () => storage().getItem(key),
    keep: (value) => storage().setItem(key, value),
    forget: () => storage().removeItem(key),
  };
}

// Forgets what the browser keeps of the account, for the browser and for the tab: every key of the
// app's but the device's, those of earlier versions of the app too.
export function forgetAccount(): void {
  for (const storage of [localStorage, sessionStorage]) {
    const keys = Array.from({ length: storage.length }, (_, index) => storage.key(index));
    for (const key of keys) {
      if (key !== null && key.startsWith(PREFIX) && !DEVICE_KEYS.has(key)) {
        storage.removeItem(key);
      }
    }
  }
}

// Whom what the browser keeps is kept for: one person, where accounts are off, or an account.
export type Keeper = { kind: "one person" } | { kind: "account"; name: string };

const KEPT_FOR = kept("keptFor");

function keptForOf(keeper: Keeper | undefined): string | undefined {
  if (keeper === undefined) {
    return undefined;
  }
  return keeper.kind === "one person" ? ONE_PERSON : `account ${keeper.name}`;
}

// Whether what the browser keeps was last kept for one person.
export function keptForOnePerson(): boolean {
  return KEPT_FOR.read() === ONE_PERSON;
}

// Notes whom the browser keeps what it keeps for, none while no one is signed in, having forgotten
// what it kept for another. What a browser kept before there were accounts, for no one named, was
// one person's, and stays.
export function keepFor(keeper: Keeper | undefined): void {
  const before = KEPT_FOR.read() ?? undefined;
  const now = keptForOf(keeper);
  if (before !== undefined && before !== now) {
    forgetAccount();
  }
  if (now === undefined) {
    KEPT_FOR.forget();
  } else {
    KEPT_FOR.keep(now);
  }
}
