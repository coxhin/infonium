// What the reader does to move in what they read, or to point elsewhere, as a press on a citation
// does: after it, the place is theirs.
export const READER_INPUT = ["wheel", "touchmove", "keydown", "pointerdown"] as const;
export type ReaderInput = (typeof READER_INPUT)[number];

// Escape can belong to the input method, including on the key that ends composition.
const COMPOSING_KEY_CODE = 229;

export function dismissesPreview(event: KeyboardEvent): boolean {
  return (
    event.key === "Escape" &&
    !event.defaultPrevented &&
    !event.isComposing &&
    event.keyCode !== COMPOSING_KEY_CODE
  );
}

// The window is told nothing of what happens in the frame of a kept page, whose page has an origin
// of its own: its agent tells the reader of the reader's input there (pagetalk.ts), which tells it
// here, as an event of the same kind.
export const inFrames = /* @__PURE__ */ new EventTarget();
// Ask a visible kept page to report the mouse there once all buttons are up. It need
// not send a stream of events while the reader is working inside the frame.
export const WATCH_FRAME_POINTER = "watchpointer";

export function heardInFrame(input: ReaderInput | "pointerenter" | "dismisspreview"): void {
  inFrames.dispatchEvent(new Event(input));
}

// What hears everything that happens in the window: the window, and what tells of the input in
// its frames.
export function hearingAll(): EventTarget[] {
  return [window, inFrames];
}
