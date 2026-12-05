import { useEffect, useSyncExternalStore } from "react";
import {
  drawPageFor,
  markWelcomed,
  onSessionEnded,
  readSession,
  Refused,
  register as sendRegistration,
  signIn as sendSignIn,
  signOut as sendSignOut,
  stopSending,
  type Account,
  type Registration,
  type Session,
} from "./client";
import { giveUpTexts, noteNotKept } from "./notekeeping";
import {
  forgetAccount,
  forgetFor,
  keepFor,
  kept,
  keptForOnePerson,
  stopKeepingForAccount,
  type Keeper,
} from "./browserkeeping";

// Whom the app is for in this browser, as the service tells it by the session the browser's
// cookie carries: one person, where accounts are off; where they are on, nobody signed in, who
// may have been signed in until the session ended, or an account. Until the service answers,
// nobody is known, and a service that does not answer is told as such.
//
// What the page holds of an account is let go by loading the page again: as the account signs
// out, and as the session is found to have ended, here or elsewhere, by a request refused for it.
// The address loses the item or note it opened, and the browser forgets what it keeps of the
// account: only the device's own choices stay, and what another window has kept since for another
// account signed in there. So no part of the app needs to forget anything by
// itself, and the next person at the browser starts from nothing of the last one. The browser's
// other windows of the app load again as well when an account signs in or out in one of them:
// they share its cookie, and would otherwise go on showing the account that was. A page where a
// note holds text not kept as its session ends does not load again, which would lose the text: it
// stays as it is, for the text to be copied, sends nothing more, and loads again at the entrance
// when the reader says.
//
// The browser also keeps whom what it keeps was for, and the tab whom what it keeps alone was for.
// Where the service names another as the page opens, as after accounts were turned on or off,
// after a session ended while no page was open, or in a tab restored after another account
// signed in elsewhere in the browser, what was kept is forgotten before the app is drawn. Where it
// was one person, the page draws the app at once as it next opens, as before there were accounts,
// and asks the service only after.
export type Visitor =
  | { kind: "asking" }
  | { kind: "unanswered"; error: unknown }
  | { kind: "single_user" }
  | { kind: "signed_out"; ended: boolean }
  | { kind: "signed_in"; account: Account }
  // The session ended while the note named held text not kept: the account's, or one person's,
  // where accounts were turned on since.
  | { kind: "ended"; account: Account | undefined; note: string };

// Set as the page is loaded again because the session ended, for the entrance to say so once.
const ENDED = kept("sessionEnded");
const ENDED_MARK = "ended";
// Where the app's windows in this browser tell one another that the account changed.
const WINDOWS = "infonium.account";
const CHANGED = "changed";

let visitor: Visitor = keptForOnePerson() ? { kind: "single_user" } : { kind: "asking" };
// Whether the service was asked whom the app is for as the app was first drawn.
let asked = false;
// The page is being loaded again, or the account is signing out: a refusal for a session that has
// ended changes nothing more.
let leaving = false;
// Whether the session of a page held for a note's text was found ended by a refusal, rather than
// by another window's change, for the entrance to say so.
let endedByRefusal = false;
const listeners = new Set<() => void>();
const windows = new BroadcastChannel(WINDOWS);

function hold(next: Visitor): void {
  visitor = next;
  drawPageFor(next.kind === "signed_in" ? next.account.owner : null);
  listeners.forEach((notify) => notify());
}

function onVisitorChange(notify: () => void): () => void {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

// Loads the page again, at no item or note, with nothing of the account kept by the browser.
// Where the browser asks before leaving the page, as for a note's text not kept, and the reader
// stays, the next press lets a later refusal load it again.
function loadAgain(ended: boolean): void {
  leaving = true;
  stopKeepingForAccount();
  forgetFor(keeperOf(visitor));
  if (ended) {
    ENDED.keep(ENDED_MARK);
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

// The session ended, as a request found or another window told: the page sends nothing more,
// keeps nothing more of the account in the browser and forgets what the browser keeps of it, and
// loads again unless a note holds text not kept, which it then keeps on show, saying that the
// sign-in ended (endednotice.tsx).
function endHere(byRefusal: boolean): void {
  stopSending();
  stopKeepingForAccount();
  const note = noteNotKept();
  if (note === undefined) {
    loadAgain(byRefusal);
    return;
  }
  forgetFor(keeperOf(visitor));
  if (byRefusal) {
    ENDED.keep(ENDED_MARK);
  }
  endedByRefusal = byRefusal;
  hold({ kind: "ended", account: visitor.kind === "signed_in" ? visitor.account : undefined, note });
}

// Leaves a page held for a note's text for the entrance, the text given up.
export function goToEntrance(): void {
  giveUpTexts();
  loadAgain(endedByRefusal);
}

// Whether the page was loaded again because the session ended, which is said once.
function takeEnded(): boolean {
  const ended = ENDED.read() === ENDED_MARK;
  ENDED.forget();
  return ended;
}

// Whom what the browser keeps is kept for, as the visitor is: for a page held for a note's text,
// whom it was kept for as the session ended.
function keeperOf(visitor: Visitor): Keeper | undefined {
  switch (visitor.kind) {
    case "single_user":
      return { kind: "one person" };
    case "signed_in":
      return { kind: "account", name: visitor.account.name };
    case "ended":
      return visitor.account === undefined
        ? { kind: "one person" }
        : { kind: "account", name: visitor.account.name };
    default:
      return undefined;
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
    endHere(visitor.kind === "signed_in");
  }
});

windows.addEventListener("message", (event: MessageEvent) => {
  if (event.data !== CHANGED || leaving || visitor.kind === "ended") {
    return;
  }
  if (visitor.kind === "signed_in" || visitor.kind === "single_user") {
    endHere(false);
  } else {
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
      keepFor(keeperOf(answered));
      if (!drawn) {
        hold(answered);
      }
    },
    (error: unknown) => drawn || hold({ kind: "unanswered", error }),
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
  keepFor(keeperOf(entered));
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
