import { useEffect, useEffectEvent } from "react";
import { isSending } from "./client";

// A document belongs to one revision of one owner's item. Only its identity and the
// language travel between windows. Each reader gets the words from its own session.
const windows = new BroadcastChannel("infonium.translation");
const RETURN_DELAY_MS = 100;

export function translationChanged(documentId: string, language: string): void {
  if (isSending()) {
    windows.postMessage({ documentId, language });
  }
}

// A change in this browser is announced only by the window that wrote it. Returning
// also catches changes made on another device. A hidden tab waits until it is shown.
export function useTranslationWindows(
  documentId: string,
  language: string | undefined,
  wanted: boolean,
  refresh: (changed: boolean) => void,
): void {
  const read = useEffectEvent(refresh);
  useEffect(() => {
    if (!wanted) {
      return;
    }
    const own = new AbortController();
    let timer: number | undefined;
    let changed = false;
    function returned() {
      if (document.visibilityState !== "visible" || timer !== undefined) {
        return;
      }
      // A tab coming to the front can receive both visibilitychange and focus.
      timer = window.setTimeout(() => {
        timer = undefined;
        if (document.visibilityState === "visible" && isSending()) {
          read(changed);
          changed = false;
        }
      }, RETURN_DELAY_MS);
    }
    windows.addEventListener(
      "message",
      (event: MessageEvent) => {
        if (event.data?.documentId === documentId && event.data.language === language) {
          changed = true;
          returned();
        }
      },
      { signal: own.signal },
    );
    document.addEventListener("visibilitychange", returned, { signal: own.signal });
    addEventListener("focus", returned, { signal: own.signal });
    return () => {
      own.abort();
      clearTimeout(timer);
    };
  }, [documentId, language, wanted]);
}
