import { useEffect, useLayoutEffect, useRef, type RefObject } from "react";
import { readEntry, Refused } from "./client";

// How often the service is asked whether it can be reached while the frame shows nothing; how
// many times in a row it is not reached before the page is said not to have arrived, as a phone
// may lose one request on the way; and how long the frame is waited for, while the service can be
// reached, before its page is asked for again, once, and then before it is said not to have
// arrived.
const PROBE_PERIOD_MS = 5_000;
const UNREACHED_TIMES = 2;
const ASKED_AGAIN_MS = 20_000;

// Watches, while `watching`, whether the page of an item arrives in a frame, as Safari's engine
// does not tell: it fires no load event for a frame whose page did not arrive, and leaves the frame
// its empty document. While the frame shows nothing, the service is asked every few seconds, one
// request at a time, whether it can be reached. Not reached twice in a row, the page did not
// arrive, as other browsers tell at once. Reached, the page, which may have been lost on the way,
// is asked for again after a while, once, by `askAgain`; and where it still does not come, it did
// not arrive. `onUnarrived` is told so, once. `shows` tells whether the page has arrived, as its
// agent has said hello, and is asked before each request; a page that goes after it arrived, as
// when the frame is loaded again, is watched for anew.
export function useFrameArrival(
  watching: boolean,
  itemId: string,
  frame: RefObject<HTMLIFrameElement | null>,
  shows: () => boolean,
  askAgain: () => void,
  onUnarrived: () => void,
): void {
  const latest = useRef({ shows, askAgain, onUnarrived });
  useLayoutEffect(() => {
    latest.current = { shows, askAgain, onUnarrived };
  });
  useEffect(() => {
    if (!watching) {
      return;
    }
    let live = true;
    let since = Date.now();
    let askedAgain = false;
    let probing = false;
    let unreached = 0;
    function unarrived() {
      if (live && !latest.current.shows()) {
        live = false;
        clearInterval(probes);
        latest.current.onUnarrived();
      }
    }
    const probes = setInterval(() => {
      // A page that has arrived may go again, as when the frame is loaded again: its arrival is
      // watched from the last time it was seen.
      if (latest.current.shows()) {
        since = Date.now();
        askedAgain = false;
        unreached = 0;
        return;
      }
      if (probing) {
        return;
      }
      probing = true;
      readEntry(itemId)
        .then(
          () => {
            unreached = 0;
            const element = frame.current;
            // The page may have arrived while the request was on its way.
            if (
              !live ||
              element === null ||
              Date.now() - since < ASKED_AGAIN_MS ||
              latest.current.shows()
            ) {
              return;
            }
            if (askedAgain) {
              unarrived();
              return;
            }
            askedAgain = true;
            since = Date.now();
            latest.current.askAgain();
          },
          (error: unknown) => {
            // A request that was answered, by the service or a gateway before it, tells that the
            // way to the service holds; one that reached nothing tells that the page could not
            // have arrived either.
            unreached = error instanceof Refused ? 0 : unreached + 1;
            if (unreached >= UNREACHED_TIMES) {
              unarrived();
            }
          },
        )
        .finally(() => {
          probing = false;
        });
    }, PROBE_PERIOD_MS);
    return () => {
      live = false;
      clearInterval(probes);
    };
  }, [watching, itemId, frame]);
}
