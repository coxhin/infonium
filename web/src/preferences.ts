import { useEffect, useSyncExternalStore } from "react";
import {
  changePreferences as sendChange,
  isSending,
  readPreferences as fetchPreferences,
  requestReason,
  type Preferences,
  type PreferencesChange,
} from "./client";
import { kept } from "./browserkeeping";
import { setInterfaceLanguage } from "./words";

// The owner's preferences, as the service keeps them, held for every component. They are read
// when the app starts and again whenever its window comes back into view, so that a change made
// on another device shows. A change shows at once and is sent to the service; refused, it is
// undone, and why is said by the places on show that say that preference's refusals, until a
// later change is answered or the last of those places is left. The app's other windows in this
// browser follow a change: what the service answered is put where they hear of it.

// A change the service refused, and why.
export type PreferenceRefusal = { asked: PreferencesChange; reason: string };

export type PreferencesHeld = {
  preferences: Preferences | undefined;
  // Why the preferences could not be read, while none are held.
  unread: string | undefined;
  refusal: PreferenceRefusal | undefined;
};

// What the service last answered, for the app's other windows in this browser.
const SHARED = kept("preferences");
// Where this browser kept the models chosen before the service kept them, by the preference
// each became.
const KEPT_CHOICES = [
  ["translation_model", kept("translationModel")],
  ["answering_model", kept("answeringModel")],
] as const;

let held: PreferencesHeld = { preferences: undefined, unread: undefined, refusal: undefined };
const listeners = new Set<() => void>();
// The number of the last change asked for. Changes are sent one after another, so that the
// service takes them in the order they were made, and only the answer to the last is shown: an
// earlier answer, or a reading begun before the last change, would show the change undone until
// the last answer came. A reading waits for the changes sent before it, whose answer it would
// otherwise show undone if it overtook them.
let changes = 0;
let sending: Promise<unknown> = Promise.resolve();
let choicesMoved = false;
// How many places on show say why a change of each preference was refused. A refusal is held
// only while a place that says it is on show: one answered when none is, after a menu closed on
// its choice or a page was left, would be said later in a place where that change was not made.
const sayers = new Map<keyof Preferences, number>();

// The interface language follows the preferences while the page sends: one whose session has ended
// does not set the device's language, which its other windows follow, to its account's.
function hold(next: PreferencesHeld): void {
  held = next;
  if (next.preferences !== undefined && isSending()) {
    setInterfaceLanguage(next.preferences.interface_language);
  }
  listeners.forEach((notify) => notify());
}

function onHeldChange(notify: () => void): () => void {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

function answered(preferences: Preferences, refusal: PreferenceRefusal | undefined): void {
  SHARED.keep(JSON.stringify(preferences));
  hold({ preferences, unread: undefined, refusal });
}

// The preferences the change names, as they were.
function undone(change: PreferencesChange, before: Preferences): Partial<Preferences> {
  return Object.fromEntries(
    Object.keys(change).map((name) => [name, before[name as keyof Preferences]]),
  );
}

function send(change: PreferencesChange, onRefused: (reason: string) => void): void {
  const before = held.preferences;
  if (before === undefined) {
    return;
  }
  changes += 1;
  const number = changes;
  const { chat_efforts: choices, ...others } = change;
  const next = { ...before, ...others };
  if (choices !== undefined) {
    next.chat_efforts = { ...before.chat_efforts };
    for (const [model, effort] of Object.entries(choices)) {
      if (effort === null) {
        delete next.chat_efforts[model];
      } else {
        next.chat_efforts[model] = effort;
      }
    }
  }
  hold({ ...held, preferences: next });
  sending = sending.then(() =>
    sendChange(change).then(
      (preferences) => {
        if (number === changes) {
          answered(preferences, undefined);
        }
      },
      (error: unknown) => {
        const shown = held.preferences;
        if (number === changes && shown !== undefined) {
          hold({ ...held, preferences: { ...shown, ...undone(change, before) } });
        }
        onRefused(requestReason(error));
        readPreferences();
      },
    ),
  );
}

// A model this browser chose before the service kept the choice is sent once, where it differs
// from the preference, and forgotten; one the service no longer offers, or cannot reach, is
// dropped unsaid. Each is sent by itself, so that one refused takes no other with it.
function moveKeptChoices(preferences: Preferences): void {
  if (choicesMoved) {
    return;
  }
  choicesMoved = true;
  for (const [name, choice] of KEPT_CHOICES) {
    const chosen = choice.read();
    if (chosen !== null && chosen !== preferences[name]) {
      send({ [name]: chosen }, () => undefined);
    }
    choice.forget();
  }
}

// Settles once every change asked for so far has been answered: a request whose answer depends on
// the preferences, as a translation's on the reading language, waits for it, so that a change sent
// a moment before has reached the service when the request does.
export function preferencesSent(): Promise<void> {
  return sending.then(
    () => undefined,
    () => undefined,
  );
}

// Reads the preferences from the service, once the changes sent before have been answered;
// until they are first read, why they could not be is held instead.
export function readPreferences(): void {
  const asked = changes;
  preferencesSent()
    .then(fetchPreferences)
    .then(
      (preferences) => {
        if (asked === changes) {
          answered(preferences, held.refusal);
        }
        moveKeptChoices(preferences);
      },
      (error: unknown) => {
        if (held.preferences === undefined) {
          hold({ ...held, unread: requestReason(error) });
        }
      },
    );
}

function isSaid(change: PreferencesChange): boolean {
  return Object.keys(change).some((name) => (sayers.get(name as keyof Preferences) ?? 0) > 0);
}

// Shows the change at once and sends it; one the service refuses is undone, and why is held
// while a place that says it is on show.
export function changePreferences(change: PreferencesChange): void {
  send(change, (reason) => {
    if (isSaid(change)) {
      hold({ ...held, refusal: { asked: change, reason } });
    }
  });
}

// A page whose session ended sends nothing more and follows no other window: what another window
// keeps since is another account's, or nobody's.
function followAnotherWindow(event: StorageEvent): void {
  if (event.key === SHARED.key && event.newValue !== null && isSending()) {
    hold({ ...held, preferences: JSON.parse(event.newValue) as Preferences, unread: undefined });
  }
}

// Reads the preferences as the app starts and whenever its window comes back into view, and
// follows the changes its other windows make. The app uses it once.
export function usePreferencesKept(): void {
  useEffect(() => {
    readPreferences();
    const own = new AbortController();
    document.addEventListener(
      "visibilitychange",
      () => document.visibilityState === "visible" && readPreferences(),
      { signal: own.signal },
    );
    addEventListener("storage", followAnotherWindow, { signal: own.signal });
    return () => own.abort();
  }, []);
}

// The preferences as they apply; none until they are first read.
export function usePreferences(): Preferences | undefined {
  return useSyncExternalStore(onHeldChange, () => held.preferences);
}

export function usePreferencesHeld(): PreferencesHeld {
  return useSyncExternalStore(onHeldChange, () => held);
}

// Why a change of the preference was refused, for a place that says it while it is on show. The
// refusal is forgotten when the last place that says it is left, so that it is not said again
// when one is shown later.
export function useRefused(name: keyof Preferences): string | undefined {
  const { refusal } = usePreferencesHeld();
  useEffect(() => {
    sayers.set(name, (sayers.get(name) ?? 0) + 1);
    return () => {
      sayers.set(name, (sayers.get(name) ?? 0) - 1);
      if (held.refusal !== undefined && !isSaid(held.refusal.asked)) {
        hold({ ...held, refusal: undefined });
      }
    };
  }, [name]);
  return refusal !== undefined && name in refusal.asked ? refusal.reason : undefined;
}
