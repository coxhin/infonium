import { useEffect, useSyncExternalStore } from "react";
import {
  markWelcomed,
  onSessionEnded,
  readSession,
  Refused,
  register as sendRegistration,
  requestReason,
  signIn as sendSignIn,
  signOut as sendSignOut,
  type Account,
  type Registration,
  type Session,
} from "./client";
import { isDeviceKey } from "./devicekeys";
import { everyTextKept } from "./notekeeping";
import { wordsNow, type Words } from "./words";

// Whom the app is for in this browser, as the service tells it by the session the browser's
// cookie carries: one person, where accounts are off; where they are on, nobody signed in, who
// may have been signed in until the session ended, or an account. Until the service answers,
// nobody is known, and a service that does not answer is told as such.
//
// What the page holds of an account is let go by loading the page again: as the account signs
// out, and as the session is found to have ended, here or elsewhere, by a request refused for it.
// The address loses the item or note it opened, and the browser forgets what it keeps of the
// account; only the device's own choices stay. So no part of the app needs to forget anything by
// itself, and the next person at the browser starts from nothing of the last one. The browser's
// other windows of the app load again as well when an account signs in or out in one of them:
// they share its cookie, and would otherwise go on showing the account that was.
//
// The browser also keeps whom what it keeps was for. Where the service names another as the page
// opens, as after accounts were turned on or off, or after a session ended while no page was
// open, what was kept is forgotten before the app is drawn. Where it was one person, the page
// draws the app at once as it next opens, as before there were accounts, and asks the service
// only after.
export type Visitor =
  | { kind: "asking" }
  | { kind: "unanswered"; reason: string }
  | { kind: "single_user" }
  | { kind: "signed_out"; ended: boolean }
  | { kind: "signed_in"; account: Account };

// What the browser keeps under the app's names is the account's, but for the device's own
// choices (devicekeys.ts).
const KEY_PREFIX = "infonium.";
// Set as the page is loaded again because the session ended, for the entrance to say so once.
const ENDED_KEY = "infonium.sessionEnded";
const ENDED = "ended";
// Whom what the browser keeps was kept for: one person, or an account by its name.
const KEPT_FOR_KEY = "infonium.keptFor";
const ONE_PERSON = "one person";
// Where the app's windows in this browser tell one another that the account changed.
const WINDOWS = "infonium.account";
const CHANGED = "changed";
// How long signing out waits for the notes of this visit to be kept.
const KEEPING_WAIT_MS = 10_000;
const NOT_KEPT_IN_TIME: Words = {
  zh: "等了 10 秒还没保存完",
  en: "it is still not kept after 10 seconds",
};

let visitor: Visitor =
  localStorage.getItem(KEPT_FOR_KEY) === ONE_PERSON ? { kind: "single_user" } : { kind: "asking" };
// Whether the service was asked whom the app is for as the app was first drawn.
let asked = false;
// The page is being loaded again, or the account is signing out: a refusal for a session that has
// ended changes nothing more.
let leaving = false;
const listeners = new Set<() => void>();
const windows = new BroadcastChannel(WINDOWS);

function hold(next: Visitor): void {
  visitor = next;
  listeners.forEach((notify) => notify());
}

function onVisitorChange(notify: () => void): () => void {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

function forgetAccount(): void {
  for (const storage of [localStorage, sessionStorage]) {
    const keys = Array.from({ length: storage.length }, (_, index) => storage.key(index));
    for (const key of keys) {
      if (key !== null && key.startsWith(KEY_PREFIX) && !isDeviceKey(key)) {
        storage.removeItem(key);
      }
    }
  }
}

// Loads the page again, at no item or note, with nothing of the account kept by the browser.
// Where the browser asks before leaving the page, as for a note's text not kept, and the reader
// stays, the next press lets a later refusal load it again.
function loadAgain(ended: boolean): void {
  leaving = true;
  forgetAccount();
  if (ended) {
    sessionStorage.setItem(ENDED_KEY, ENDED);
  }
  history.replaceState(null, "", `${location.pathname}${location.search}`);
  location.reload();
  addEventListener(
    "pointerdown",
    () => {
      leaving = false;
    },
    { capture: true, once: true },
  );
}

// Whether the page was loaded again because the session ended, which is said once.
function takeEnded(): boolean {
  const ended = sessionStorage.getItem(ENDED_KEY) === ENDED;
  sessionStorage.removeItem(ENDED_KEY);
  return ended;
}

function keptFor(visitor: Visitor): string | undefined {
  switch (visitor.kind) {
    case "single_user":
      return ONE_PERSON;
    case "signed_in":
      return `account ${visitor.account.name}`;
    default:
      return undefined;
  }
}

// Notes whom the browser keeps what it keeps for, having forgotten what it kept for another. What
// a browser kept before there were accounts, for no one named, was one person's, and stays.
function keepFor(next: Visitor): void {
  const before = localStorage.getItem(KEPT_FOR_KEY) ?? undefined;
  const now = keptFor(next);
  if (before !== undefined && before !== now) {
    forgetAccount();
  }
  if (now === undefined) {
    localStorage.removeItem(KEPT_FOR_KEY);
  } else {
    localStorage.setItem(KEPT_FOR_KEY, now);
  }
}

function visitorOf(session: Session): Visitor {
  switch (session.kind) {
    case "single_user":
      return { kind: "single_user" };
    case "signed_out":
      return { kind: "signed_out", ended: takeEnded() };
    case "signed_in":
      return { kind: "signed_in", account: session.account };
  }
}

// A request refused for want of a session ends what the page holds: the account's, whose session
// ended, or one person's, where accounts were turned on since the page opened.
onSessionEnded(() => {
  if (!leaving && (visitor.kind === "signed_in" || visitor.kind === "single_user")) {
    loadAgain(visitor.kind === "signed_in");
  }
});

windows.addEventListener("message", (event: MessageEvent) => {
  if (event.data === CHANGED && !leaving) {
    loadAgain(false);
  }
});

// Asks the service whom the app is for, as the app is first drawn and when a reader tries again.
// Where the app was drawn at once for one person and the service names someone else now, the
// page loads again: what it drew asked the service for one person. Where the service does not
// answer, the app drawn for one person stays, and says so where it reads its lists, as it did
// before there were accounts.
export function readVisitor(): void {
  const drawn = visitor.kind === "single_user";
  if (!drawn) {
    hold({ kind: "asking" });
  }
  readSession().then(
    (session) => {
      const answered = visitorOf(session);
      if (drawn && answered.kind !== "single_user") {
        loadAgain(false);
        return;
      }
      keepFor(answered);
      if (!drawn) {
        hold(answered);
      }
    },
    (error: unknown) => drawn || hold({ kind: "unanswered", reason: requestReason(error) }),
  );
}

// Asks whom the app is for once, as the app is first drawn, from the component that draws it. The
// components inside have sent their own requests by then, as their effects go first: where the app
// is drawn at once for one person, the question would otherwise hold the last of those requests
// back by a round trip, as the browser opens only a few connections to one service at a time.
export function useVisitorAsked(): void {
  useEffect(() => {
    if (!asked) {
      asked = true;
      readVisitor();
    }
  }, []);
}

export function useVisitor(): Visitor {
  return useSyncExternalStore(onVisitorChange, () => visitor);
}

function enter(account: Account): void {
  const entered: Visitor = { kind: "signed_in", account };
  forgetAccount();
  keepFor(entered);
  windows.postMessage(CHANGED);
  hold(entered);
}

// Signs in, or registers, and the app is the account's. What the browser kept of an earlier
// visit, as one before accounts were on, is forgotten first. A refusal is thrown, for the
// entrance to say.
export async function signIn(name: string, password: string): Promise<void> {
  enter(await sendSignIn(name, password));
}

export async function register(registration: Registration): Promise<void> {
  enter(await sendRegistration(registration));
}

// The account's welcome is behind it, and the app opens.
export async function finishWelcome(): Promise<void> {
  hold({ kind: "signed_in", account: await markWelcomed() });
}

// Waits for the notes of this visit to be kept, for a while at most; fails with why one is not.
export function notesKept(): Promise<void> {
  return Promise.race([
    everyTextKept(),
    new Promise<void>((_, reject) => {
      setTimeout(() => reject(new Error(wordsNow(NOT_KEPT_IN_TIME))), KEEPING_WAIT_MS);
    }),
  ]);
}

// Ends the session and loads the page again, at the entrance; fails, and stays, where the service
// does not end it. A session that had ended already is as good as one ended now.
export async function signOut(): Promise<void> {
  leaving = true;
  try {
    await sendSignOut();
  } catch (error) {
    if (!(error instanceof Refused && error.kind === "not_signed_in")) {
      leaving = false;
      throw error;
    }
  }
  windows.postMessage(CHANGED);
  loadAgain(false);
}
