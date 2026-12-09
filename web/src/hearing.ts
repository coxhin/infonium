// What the reader does to move in what they read, or to point elsewhere, as a press on a citation
// does: after it, the place is theirs.
export const READER_INPUT = ["wheel", "touchmove", "keydown", "pointerdown"] as const;
export type ReaderInput = (typeof READER_INPUT)[number];

// The window is told nothing of what happens in the frame of a kept page, whose page has an origin
// of its own: its agent tells the reader of the reader's input there (pagetalk.ts), which tells it
// here, as an event of the same kind.
const inFrames = /* @__PURE__ */ new EventTarget();

export function heardInFrame(input: ReaderInput): void {
  inFrames.dispatchEvent(new Event(input));
}

// What hears everything that happens in the window: the window, and what tells of the input in
// its frames.
export function hearingAll(): EventTarget[] {
  return [window, inFrames];
}
