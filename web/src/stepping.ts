import { useSyncExternalStore } from "react";
import { READ_LINK } from "./links";

// The steps of the tab's history. Each step notes the link of the step it was taken from, so that
// the phone's ‹ can tell whether Back lands where it leads (phone.tsx): a step made by a link
// followed, by the address set or by Back's way forward is noted as the window tells of it; one
// that takes the place of another keeps what that one was taken from. A step of the phone's that
// has no address of its own, as the layer of an import, is a step at the address it was taken at
// that names the layer it shows; going back from it shows what that address shows.

// A layer of the phone that has no address of its own: the import of the reading tab, the form that
// subscribes, there or in the subscriptions tab, and a note being made before the library keeps it.
export type Unaddressed = "import" | "subscribe" | "note";

// What a step of the history notes: the link of the step it was taken from, none where that is not
// known, as for the first step the app was opened at, and the layer it shows, if it has no address.
type Stamp = { from: string | null; layer?: Unaddressed };

// The key the stamp is kept under in the step's state.
const KEY = "infonium.step";

const listeners = new Set<() => void>();
// The step that takes the place of the window's own, as the app asks for it: its link, and what it
// keeps of the step it replaces.
let replacing: { link: string; stamp: Stamp } | undefined;

function stampOf(state: unknown): Stamp | undefined {
  if (typeof state !== "object" || state === null || !(KEY in state)) {
    return undefined;
  }
  return (state as Record<typeof KEY, Stamp>)[KEY];
}

function stateWith(stamp: Stamp): object {
  const state: unknown = history.state;
  return { ...(typeof state === "object" && state !== null ? state : {}), [KEY]: stamp };
}

function tell(): void {
  listeners.forEach((notify) => notify());
}

function onChange(notify: () => void): () => void {
  listeners.add(notify);
  addEventListener("popstate", notify);
  addEventListener("hashchange", notify);
  return () => {
    listeners.delete(notify);
    removeEventListener("popstate", notify);
    removeEventListener("hashchange", notify);
  };
}

// The link of a step: the empty address opens the reading space with nothing open, as its link
// does, and is noted as that link, so that a step taken from it is known to be taken from there.
function hashOf(url: string): string {
  return new URL(url).hash || READ_LINK;
}

// The link of the step the window is at, as a step is noted.
export function hashNow(): string {
  return location.hash || READ_LINK;
}

// The step the app opens at is noted as taken from nowhere known; one gone back or forward to
// keeps what it noted. Node, which reads the modules that read this one for their tests, has no
// window.
if (typeof window !== "undefined") {
  if (stampOf(history.state) === undefined) {
    history.replaceState(stateWith({ from: null }), "");
  }
  addEventListener("hashchange", (event) => {
    // A change told after another has followed it is noted by the later one, which tells of the
    // step the window is at.
    if (location.href !== event.newURL) {
      return;
    }
    // WebKit keeps the state of the step an address replaces, its layer without an address too,
    // so the app's own replacing writes its stamp over whatever the step holds.
    const kept = replacing?.link === location.hash ? replacing.stamp : undefined;
    replacing = undefined;
    if (kept !== undefined || stampOf(history.state) === undefined) {
      history.replaceState(stateWith(kept ?? { from: hashOf(event.oldURL) }), "");
    }
  });
}

// The link of the step the window is at was taken from, if it is known.
export function takenFrom(): string | null | undefined {
  return stampOf(history.state)?.from;
}

// The layer without an address the step the window is at shows, if any.
export function unaddressedNow(): Unaddressed | undefined {
  return stampOf(history.state)?.layer;
}

// The same, for the app to draw: as the window goes back or forward to another step, or one is
// taken.
export function useUnaddressed(): Unaddressed | undefined {
  return useSyncExternalStore(onChange, unaddressedNow);
}

// Puts an address in place of the one the window is at, without a step of its own; the step keeps
// what the one it replaces was taken from, and shows no layer without an address any more, also
// where the address is the one the window is at.
export function replaceAddress(link: string): void {
  const stamp = { from: takenFrom() ?? null };
  if (link !== hashNow()) {
    replacing = { link, stamp };
    location.replace(link);
  } else if (unaddressedNow() !== undefined) {
    history.replaceState(stateWith(stamp), "");
    tell();
  }
}

// Takes a step into a layer without an address, at the address the window is at.
export function stepInto(layer: Unaddressed): void {
  history.pushState(stateWith({ from: hashNow(), layer }), "");
  tell();
}

// Shows another layer without an address in place of the one the step shows, as the import of the
// reading tab turns into the form that subscribes.
export function turnInto(layer: Unaddressed): void {
  const stamp = stampOf(history.state);
  history.replaceState(stateWith({ from: stamp?.from ?? null, layer }), "");
  tell();
}
