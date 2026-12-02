// What the reader does to move in what they read, or to point elsewhere, as a press on a citation
// does: after it, the place is theirs.
export const READER_INPUT = ["wheel", "touchmove", "keydown", "pointerdown"];

// What hears everything that happens in the window: the window, and the document of each frame in
// it, which alone is told of what happens there, as in a web page kept as it was.
export function hearingAll(): EventTarget[] {
  const framed = [...document.querySelectorAll("iframe")].map((frame) => frame.contentDocument);
  return [window, ...framed.filter((page) => page !== null)];
}
