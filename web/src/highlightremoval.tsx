import { useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { requestReason, type Highlight } from "./client";
import { CANCEL } from "./commonwords";
import { unmark } from "./highlights";
import { RisenQuestion, useClosedOutOfSight } from "./menu";
import { useOneColumn } from "./windowwidth";
import { useWords, type Words } from "./words";

// Why the service refused to remove a highlight, by highlight. The entry leaves the list as
// soon as its removal is asked for, and is drawn anew when the refusal puts it back, so the
// reason is kept apart from it.
const refusals = new Map<string, string>();
const refusalListeners = new Set<() => void>();

function refuse(highlightId: string, reason: string | undefined): void {
  if (reason === undefined) {
    refusals.delete(highlightId);
  } else {
    refusals.set(highlightId, reason);
  }
  refusalListeners.forEach((notify) => notify());
}

function onRefusal(notify: () => void): () => void {
  refusalListeners.add(notify);
  return () => {
    refusalListeners.delete(notify);
  };
}

type Removing = "idle" | "confirming";

const NOT_REMOVED: Words = { zh: "没有移除：", en: "Not removed: " };
const REMOVE_THIS: Words = { zh: "移除这条高亮", en: "Remove this highlight" };
const REMOVE: Words = { zh: "移除", en: "Remove" };
const CONFIRMING: Words = { zh: "确认移除高亮", en: "Confirm removing the highlight" };
const REMOVE_ASKED: Words<(commented: boolean) => string> = {
  zh: (commented) => `移除这条高亮${commented ? "和它的批注" : ""}？`,
  en: (commented) =>
    commented ? "Remove this highlight and its comment?" : "Remove this highlight?",
};

// Removing a highlight takes its comment with it, so it is asked for twice: in the press's place,
// or in one column in an action sheet over it. Removed says that the entry has gone from the list,
// for the keyboard to be put where the reader goes on.
export function RemoveControl({
  highlight,
  onRemoved,
}: {
  highlight: Highlight;
  onRemoved: () => void;
}) {
  const say = useWords();
  const [removing, setRemoving] = useState<Removing>("idle");
  const problem = useSyncExternalStore(onRefusal, () => refusals.get(highlight.id));
  const removeButton = useRef<HTMLButtonElement>(null);
  const cancelled = useRef(false);
  const oneColumn = useOneColumn();
  useClosedOutOfSight(() => setRemoving("idle"));

  useLayoutEffect(() => {
    if (cancelled.current && removing === "idle") {
      cancelled.current = false;
      removeButton.current?.focus();
    }
  }, [removing]);

  function cancel() {
    cancelled.current = true;
    setRemoving("idle");
  }

  async function confirm() {
    refuse(highlight.id, undefined);
    onRemoved();
    try {
      await unmark(highlight.item, highlight.id);
    } catch (error) {
      refuse(highlight.id, requestReason(error));
    }
  }

  return (
    <>
      {(removing === "idle" || oneColumn) && (
        <button
          ref={removeButton}
          className="bare"
          aria-label={say(REMOVE_THIS)}
          onClick={() => {
            refuse(highlight.id, undefined);
            setRemoving("confirming");
          }}
        >
          {say(REMOVE)}
        </button>
      )}
      {removing === "confirming" && oneColumn && (
        <RisenQuestion
          opener={removeButton}
          label={say(CONFIRMING)}
          onLeave={(refocus) => (refocus ? cancel() : setRemoving("idle"))}
        >
          <p>{say(REMOVE_ASKED)(highlight.comment !== "")}</p>
          <div className="choices">
            <button className="danger" onClick={() => void confirm()}>
              {say(REMOVE)}
            </button>
          </div>
        </RisenQuestion>
      )}
      {removing === "confirming" && !oneColumn && (
        <span
          className="confirm"
          role="group"
          aria-label={say(CONFIRMING)}
          onKeyDown={(event) => event.key === "Escape" && cancel()}
        >
          {say(REMOVE_ASKED)(highlight.comment !== "")}
          <button className="bare danger" onClick={() => void confirm()}>
            {say(REMOVE)}
          </button>
          <button className="bare" autoFocus onClick={cancel}>
            {say(CANCEL)}
          </button>
        </span>
      )}
      {problem !== undefined && (
        <span className="status failed" role="alert">
          {say(NOT_REMOVED)}
          {problem}
        </span>
      )}
    </>
  );
}
