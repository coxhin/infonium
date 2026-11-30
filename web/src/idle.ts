// Runs a piece of work at a moment the browser is idle, or once the wait, in milliseconds, is
// over, and gives back what calls it off. Safari cannot tell of such a moment: there the work
// runs as soon as what is under way is done.
export function whenIdle(work: () => void, wait: number): () => void {
  if (typeof requestIdleCallback === "undefined") {
    const timer = setTimeout(work);
    return () => clearTimeout(timer);
  }
  const asked = requestIdleCallback(work, { timeout: wait });
  return () => cancelIdleCallback(asked);
}
