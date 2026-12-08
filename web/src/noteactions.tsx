import { useState } from "react";
import { KEEP } from "./commonwords";
import { MenuItem, Popup, useToggled } from "./menu";
import { pinNoteNow } from "./notelist";
import { usePress } from "./pressing";
import { useWords, type Words } from "./words";

// What acts on the note open in the notes space, in its head: 置顶, pressed while the note is
// pinned, and ⋯, whose 删除 asks first.

const PIN: Words = { zh: "置顶", en: "Pin" };
const NOT_PINNED: Words = { zh: "没有置顶：", en: "Not pinned: " };
const NOT_UNPINNED: Words = { zh: "没有取消置顶：", en: "Not unpinned: " };
const MORE: Words<(name: string) => string> = {
  zh: (name) => `笔记“${name}”的更多操作`,
  en: (name) => `More for the note “${name}”`,
};
const NOTE: Words<(name: string) => string> = {
  zh: (name) => `笔记“${name}”`,
  en: (name) => `Note “${name}”`,
};
const ASK_DELETE: Words = { zh: "删除…", en: "Delete…" };
const DELETE_NOTE: Words = { zh: "删除笔记", en: "Delete note" };
const DELETE_QUESTION: Words<(name: string) => string> = {
  zh: (name) => `删除笔记“${name}”？删除后不能恢复。`,
  en: (name) => `Delete the note “${name}”? It cannot be brought back.`,
};
const DELETING: Words = { zh: "正在删除…", en: "Deleting…" };
const DELETE: Words = { zh: "删除", en: "Delete" };
const NOT_DELETED: Words = { zh: "没有删除：", en: "Not deleted: " };
// The sign of the menu of more that can be done.
const MORE_SIGN = "⋯";

// 置顶: pins the note, or unpins it, through the service; the list and the sidebar follow at
// once. A note not kept yet, as one just made, cannot be pinned until it is, nor one whose pin is
// not known yet, as while the notes are read: a press sends nothing on a guess.
export function PinPress({
  noteId,
  pinned,
}: {
  noteId: string | undefined;
  pinned: boolean | undefined;
}) {
  const say = useWords();
  const { press, ask } = usePress();
  const waiting = press.state === "asking";
  return (
    <>
      <button
        className="quiet note-pin"
        aria-pressed={pinned === true}
        aria-disabled={noteId === undefined || pinned === undefined || waiting}
        onClick={() =>
          noteId !== undefined &&
          pinned !== undefined &&
          ask(() => pinNoteNow(noteId, !pinned), () => undefined)
        }
      >
        {say(PIN)}
      </button>
      {press.state === "refused" && (
        <p className="status failed note-pin-failed" role="alert">
          {say(pinned ? NOT_UNPINNED : NOT_PINNED)}
          {press.reason}
        </p>
      )}
    </>
  );
}

// ⋯: the menu of what else acts on the note, which is 删除, asked once more in the menu's place.
// A refusal is said in the question, which stays for another try.
export function NoteMenu({ name, onDelete }: { name: string; onDelete: () => Promise<void> }) {
  const say = useWords();
  const toggled = useToggled("right");
  const [asking, setAsking] = useState(false);
  const { press, ask } = usePress();
  const waiting = press.state === "asking";

  function leave(refocus: boolean) {
    setAsking(false);
    toggled.leave(refocus);
  }

  return (
    <>
      <button
        className="icon note-more"
        aria-label={say(MORE)(name)}
        title={say(MORE)(name)}
        aria-haspopup="menu"
        {...toggled.control}
      >
        <span aria-hidden="true">{MORE_SIGN}</span>
      </button>
      {toggled.opening !== undefined && !asking && (
        <Popup opening={toggled.opening} role="menu" label={say(NOTE)(name)} onLeave={leave}>
          <MenuItem onChoose={() => setAsking(true)}>{say(ASK_DELETE)}</MenuItem>
        </Popup>
      )}
      {toggled.opening !== undefined && asking && (
        <Popup
          key="question"
          opening={toggled.opening}
          role="dialog"
          label={say(DELETE_NOTE)}
          onLeave={leave}
        >
          <p>{say(DELETE_QUESTION)(name)}</p>
          <div className="choices">
            <button
              className="danger"
              aria-disabled={waiting}
              onClick={() => ask(onDelete, () => leave(false))}
            >
              {say(waiting ? DELETING : DELETE)}
            </button>
            <button className="quiet" data-autofocus onClick={() => leave(true)}>
              {say(KEEP)}
            </button>
          </div>
          {press.state === "refused" && (
            <p className="status failed" role="alert">
              {say(NOT_DELETED)}
              {press.reason}
            </p>
          )}
        </Popup>
      )}
    </>
  );
}
