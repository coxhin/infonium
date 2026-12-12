import { useRef, useState, type ReactNode, type RefObject } from "react";
import type { ItemEntry, MarkKind } from "./client";
import { itemTitle } from "./entry";
import { ITEM_ACTIONS, ItemMenu } from "./itemmenu";
import { useToggled } from "./menu";
import type { WorkAction } from "./pdfworks";
import { notDone, sayNotDone, setMark } from "./readingmarks";
import type { ReadAgain } from "./revisions";
import { TrashBar } from "./trashing";
import { useWords, type Words } from "./words";
import "./markcontrols.css";

const MARK_KINDS: readonly MarkKind[] = ["later", "archive"];
// The two presses' words, shorter in English than the menu's, for the head's room.
const HEAD_MARK_NAMES: Record<MarkKind, Words> = {
  later: { zh: "稍后读", en: "Later" },
  archive: { zh: "归档", en: "Archive" },
};
// The sign of the menu of more that can be done.
const MORE_SIGN = "⋯";

// What acts on the item open in the reader, at the end of the reader's head: 稍后读 and 归档,
// each pressed while the item has that mark, which a press gives or clears; and ⋯, whose menu
// holds the two marks as well and moves the item to the trash, or of an item in the trash restores
// it or deletes it for good. Where the head has no room for the two presses, as in one column,
// they are left out of it (markcontrols.css), and the menu has them. The line at the window's foot
// says what was done, with 撤销, or why it was not.
function MarkControls({
  entry,
  shownDocument,
  reread,
  works,
  more,
}: {
  entry: ItemEntry;
  shownDocument?: string;
  works?: WorkAction;
  reread?: ReadAgain;
  more: RefObject<HTMLButtonElement | null>;
}) {
  const say = useWords();
  const toggled = useToggled("right");
  const [asking, setAsking] = useState<MarkKind>();
  const title = itemTitle(entry);

  function press(mark: MarkKind) {
    if (asking !== undefined) {
      return;
    }
    setAsking(mark);
    setMark(entry, entry.mark?.kind === mark ? null : mark).then(
      () => setAsking(undefined),
      (error: unknown) => {
        setAsking(undefined);
        sayNotDone(notDone(error));
      },
    );
  }

  return (
    <div className="mark-controls">
      {entry.trash === null &&
        MARK_KINDS.map((mark) => (
          <button
            key={mark}
            className="quiet reader-mark"
            aria-pressed={entry.mark?.kind === mark}
            aria-disabled={asking !== undefined}
            onClick={() => press(mark)}
          >
            {say(HEAD_MARK_NAMES[mark])}
          </button>
        ))}
      <button
        ref={more}
        className="icon reader-more"
        aria-label={say(ITEM_ACTIONS)(title)}
        title={say(ITEM_ACTIONS)(title)}
        aria-haspopup="menu"
        {...toggled.control}
      >
        <span aria-hidden="true">{MORE_SIGN}</span>
      </button>
      {toggled.opening !== undefined && (
        <ItemMenu
          opening={toggled.opening}
          entry={entry}
          shownDocument={shownDocument}
          reread={reread}
          works={works}
          title={title}
          moving={undefined}
          onLeave={toggled.leave}
        />
      )}
    </div>
  );
}

// What the reader's head shows of the item open: the marks and ⋯ for its bar, and, of an item in
// the trash, the bar that says so, to stand under it. An item restored there hands the keyboard
// to ⋯.
export function useItemHead(
  entry: ItemEntry,
  shownDocument?: string,
  reread?: ReadAgain,
  works?: WorkAction,
): { controls: ReactNode; trashBar: ReactNode } {
  const more = useRef<HTMLButtonElement>(null);
  return {
    controls: (
      <MarkControls
        entry={entry}
        shownDocument={shownDocument}
        reread={reread}
        works={works}
        more={more}
      />
    ),
    trashBar:
      entry.trash === null ? undefined : (
        <TrashBar
          entry={entry}
          trash={entry.trash}
          onRestored={() => more.current?.focus({ preventScroll: true })}
        />
      ),
  };
}
