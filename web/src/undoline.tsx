import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { OFFERED_MS, takeOffer, useOffer, withdrawOffer } from "./readingmarks";
import { useWords, type Words } from "./words";
import "./undoline.css";

const UNDO: Words = { zh: "撤销", en: "Undo" };
const UNDOING: Words = { zh: "正在撤销…", en: "Undoing…" };
const UNDO_TITLE: Words = { zh: "撤销（Ctrl+Z 或 ⌘Z）", en: "Undo (Ctrl+Z or ⌘Z)" };
// Where Ctrl+Z and ⌘Z undo what is typed, or belong to a popup, and not to the line.
const NOT_THE_LINES = 'input, textarea, select, [contenteditable="true"], .popup';

// Whether a key is the one that takes the offer: Ctrl+Z, or ⌘Z on a Mac, outside what is typed
// and outside a popup.
function isUndoKey(event: KeyboardEvent): boolean {
  const target = event.target;
  return (
    event.key.toLowerCase() === "z" &&
    (event.ctrlKey || event.metaKey) &&
    !event.shiftKey &&
    !event.altKey &&
    !(target instanceof Element && target.closest(NOT_THE_LINES) !== null)
  );
}

// The line at the window's foot that says what a change of marks or the trash did, with 撤销,
// for five seconds, and for as long as the pointer or the keyboard is in it; what a restore or a
// deletion for good did, without it; or why a change was not made. A screen reader hears what it
// says as it says it, from a region that is always there.
// The keyboard reaches 撤销 by Tab, as the last thing of the page, and by Ctrl+Z or ⌘Z wherever it
// is but in what is typed. Taken, the line goes once what was before is put back; the keyboard,
// where it was on the line, goes back to where it came from.
export function UndoLine() {
  const say = useWords();
  const offer = useOffer();
  const own = useRef<HTMLDivElement>(null);
  const cameFrom = useRef<HTMLElement | null>(null);
  const [held, setHeld] = useState(false);
  const number = offer?.number;
  const state = offer?.state;
  const offered = offer?.undo !== undefined;

  // The offer goes once its time is over, counted again from when the pointer and the keyboard
  // leave it.
  useEffect(() => {
    if (number === undefined || held || state === "undoing") {
      return undefined;
    }
    const timer = setTimeout(() => withdrawOffer(number), OFFERED_MS);
    return () => clearTimeout(timer);
  }, [number, held, state]);

  useEffect(() => {
    if (number === undefined || !offered) {
      return undefined;
    }
    const keyed = (event: KeyboardEvent) => {
      if (isUndoKey(event) && !event.defaultPrevented) {
        event.preventDefault();
        takeOffer(number);
      }
    };
    addEventListener("keydown", keyed);
    return () => removeEventListener("keydown", keyed);
  }, [number, offered]);

  useEffect(() => {
    if (offer !== undefined) {
      return;
    }
    setHeld(false);
    const back = cameFrom.current;
    cameFrom.current = null;
    if (document.activeElement === document.body && back?.isConnected === true) {
      back.focus({ preventScroll: true });
    }
  }, [offer === undefined]);

  return createPortal(
    <div
      ref={own}
      className="undo-place"
      onPointerEnter={() => setHeld(true)}
      onPointerLeave={() => setHeld(own.current?.contains(document.activeElement) ?? false)}
      onFocus={(event) => {
        const from = event.relatedTarget;
        if (from instanceof HTMLElement && !own.current?.contains(from)) {
          cameFrom.current = from;
        }
        setHeld(true);
      }}
      onBlur={(event) => {
        if (!own.current?.contains(event.relatedTarget)) {
          setHeld(false);
        }
      }}
    >
      <div role="status">
        {offer !== undefined && (
          <div key={offer.number} className="undo-line" data-state={offer.state}>
            <span className="undo-said">{say(offer.said)}</span>
            {offer.undo !== undefined && (
              <button
                type="button"
                aria-disabled={offer.state === "undoing"}
                aria-keyshortcuts="Control+Z Meta+Z"
                title={say(UNDO_TITLE)}
                onClick={() => takeOffer(offer.number)}
              >
                {say(offer.state === "undoing" ? UNDOING : UNDO)}
              </button>
            )}
          </div>
        )}
      </div>
    </div>,
    document.body,
  );
}
