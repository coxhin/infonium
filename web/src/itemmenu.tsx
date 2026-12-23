import { useId, useState, type ReactNode } from "react";
import { originalReleased } from "./archive";
import {
  canReleaseSource,
  downloadOfflineBook,
  releaseSource,
  type ItemEntry,
  type MarkKind,
} from "./client";
import { KEEP, MOVE_TO_FOLDER } from "./commonwords";
import { Field } from "./field";
import type { Placer } from "./folders";
import { useLoaded } from "./loading";
import { MenuItem, Popup, type Opening } from "./menu";
import type { WorkAction } from "./pdfworks";
import { PlaceMenu } from "./placemenu";
import { usePress } from "./pressing";
import {
  moveToTrash,
  notDone,
  restoreFromTrash,
  sayNotDone,
  setMark,
} from "./readingmarks";
import { READ_AGAIN, READING_AGAIN, ReadAgainQuestion, type ReadAgain } from "./revisions";
import { ASK_DELETE, DeleteQuestion, RESTORE } from "./trashing";
import { useWords, type Words } from "./words";
import "./itemmenu.css";

export const MARK_NAMES: Record<MarkKind, Words> = {
  later: { zh: "稍后读", en: "Read later" },
  archive: { zh: "归档", en: "Archive" },
};
const MOVE_TO_TRASH: Words = { zh: "移到回收站", en: "Move to trash" };
export const ITEM_ACTIONS: Words<(title: string) => string> = {
  zh: (title) => `“${title}”的操作`,
  en: (title) => `Actions for “${title}”`,
};
const MARKS: Words = { zh: "阅读标记", en: "Reading marks" };
const ASK_RELEASE: Words = {
  zh: "验证存档并释放原件…",
  en: "Verify archive and release original…",
};

// Gives the item the mark, or clears it where the item has it already; the line at the window's
// foot says what was done, or why it was not.
export function toggleMark(entry: ItemEntry, mark: MarkKind): void {
  setMark(entry, entry.mark?.kind === mark ? null : mark).catch((error: unknown) =>
    sayNotDone(notDone(error)),
  );
}

export function trashing(entry: ItemEntry): void {
  moveToTrash(entry).catch((error: unknown) => sayNotDone(notDone(error)));
}

export function restoring(entry: ItemEntry): void {
  restoreFromTrash(entry).catch((error: unknown) => sayNotDone(notDone(error)));
}

// An item of a menu that is checked or not, as an item's mark: pressed when checked, it clears.
function MenuCheck({
  checked,
  onChoose,
  children,
}: {
  checked: boolean;
  onChoose: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      role="menuitemcheckbox"
      aria-checked={checked}
      tabIndex={-1}
      onClick={onChoose}
    >
      {children}
    </button>
  );
}

// Keep the question tied to the revision the reader chose, even if the list refreshes.
type Release = { document: string; manual: boolean };

function ReleaseQuestion({
  opening,
  itemId,
  release: { document, manual },
  onSwitch,
  onLeave,
}: {
  opening: Opening;
  itemId: string;
  release: Release;
  onSwitch: () => void;
  onLeave: (refocus: boolean) => void;
}) {
  const say = useWords();
  const { press, ask } = usePress();
  const [typed, setTyped] = useState("");
  const waiting = press.state === "asking";
  const disabled = waiting || (manual && !typed.trim());
  const close = waiting ? say({ zh: "关闭", en: "Close" }) : undefined;
  function confirm(button: HTMLButtonElement) {
    if (disabled) return;
    ask(
      () =>
        releaseSource(
          itemId,
          manual ? { document, address: typed.trim() } : { document, lookup: "closest" },
        ),
      (receipt) => {
        // The reader can close this question and open another while Wayback answers.
        if (button.isConnected) onLeave(true);
        originalReleased(itemId, document, receipt);
      },
    );
  }
  return (
    <Popup
      opening={opening}
      role="dialog"
      label={say(ASK_RELEASE)}
      dismissLabel={close}
      onLeave={onLeave}
    >
      <p>
        {!manual && say({
          zh: "将来源网址和读取时间发给 Wayback，只查找已有存档。",
          en: "Wayback will receive the URL and reading time to find existing captures. ",
        })}
        {say({
          zh: "文件完全一致才会释放本地原件。全文、图片和笔记都会保留。",
          en: "Only an exact match will release the local original. Text, pictures and notes stay.",
        })}
      </p>
      {manual && (
        <div className="capture-address">
          <Field
            label={say({ zh: "Wayback 存档地址", en: "Wayback capture URL" })}
            type="url"
            data-autofocus
            maxLength={8192}
            placeholder="https://web.archive.org/web/…"
            value={typed}
            readOnly={waiting}
            onChange={(event) => setTyped(event.target.value)}
          />
        </div>
      )}
      {press.state === "refused" && (
        <p className="status failed" role="alert">
          {press.reason}
        </p>
      )}
      <div className="choices">
        <button
          className="danger"
          aria-disabled={disabled}
          onClick={(event) => confirm(event.currentTarget)}
        >
          {waiting
            ? say({ zh: "正在验证存档…", en: "Checking the archive…" })
            : manual
              ? say({ zh: "验证并释放", en: "Verify and release" })
              : say({ zh: "自动查找并释放", en: "Find and release" })}
        </button>
        <button className="quiet" data-autofocus onClick={() => onLeave(true)}>
          {close ?? say(KEEP)}
        </button>
        <button className="bare" aria-disabled={waiting} onClick={() => !waiting && onSwitch()}>
          {manual
            ? say({ zh: "改用自动查找", en: "Search automatically" })
            : say({ zh: "手动输入存档地址…", en: "Enter a capture URL…" })}
        </button>
      </div>
    </Popup>
  );
}

// What an item's menu offers to move it between folders: the folders, and why the item does not
// move by itself where it does not, which the menu says under its 移到分类…, unpressable.
export type Moving = { placer: Placer; unmovable: string | undefined };

// The menu of an item, which its row's ⋯ opens in every list of the reading space, and the
// reader's ⋯: its marks, 稍后读 and 归档, each checked where the item has it, which a press gives
// or clears; moving it to a folder, in the menu's place, where the menu offers that; and moving it
// to the trash. Of an item in the trash: restoring it, and deleting it for good, asked first in
// the menu's place. A choice closes the menu; the line at the window's foot says what was done,
// with 撤销, or why it was not.
export function ItemMenu({
  opening,
  entry,
  title,
  moving,
  shownDocument,
  works,
  reread,
  onLeave,
}: {
  opening: Opening;
  entry: ItemEntry;
  title: string;
  moving: Moving | undefined;
  shownDocument?: string;
  works?: WorkAction;
  reread?: ReadAgain;
  onLeave: (refocus: boolean) => void;
}) {
  const say = useWords();
  const [turned, setTurned] = useState<
    "placing" | "deleting" | "rereading" | "reread-cancelled" | Release
  >();
  const noteId = useId();

  function chosen(act: () => void): () => void {
    return () => {
      onLeave(true);
      act();
    };
  }

  const current = entry.reading.kind === "read" ? entry.reading.document : undefined;
  const document = shownDocument ?? current;
  const candidate =
    document === current && entry.trash === null && entry.origin.kind !== "upload"
      ? document
      : undefined;
  const release = useLoaded(
    () => (candidate ? canReleaseSource(entry.id, candidate) : Promise.resolve(false)),
    candidate ?? "",
  );

  if (typeof turned === "object" && turned.document === candidate) {
    return (
      <ReleaseQuestion
        key={turned.manual ? "manual" : "lookup"}
        opening={opening}
        itemId={entry.id}
        release={turned}
        onSwitch={() => setTurned({ ...turned, manual: !turned.manual })}
        onLeave={onLeave}
      />
    );
  }

  if (turned === "placing" && moving !== undefined) {
    return (
      <PlaceMenu
        opening={opening}
        what={title}
        folders={moving.placer.folders}
        current={entry.folder}
        onPlace={(folderId) =>
          moving.placer.place({ folder: folderId, subscriptions: [], items: [entry.id] })
        }
        onMake={moving.placer.make}
        onLeave={onLeave}
      />
    );
  }
  if (turned === "deleting") {
    return (
      <DeleteQuestion
        opening={opening}
        asked={{ kind: "one", entry, title }}
        onDeleted={() => onLeave(true)}
        onLeave={onLeave}
      />
    );
  }
  if (turned === "rereading" && reread?.underway === false) {
    const backToReadAgain = () => setTurned("reread-cancelled");
    return (
      <ReadAgainQuestion
        opening={opening}
        onLeave={(refocus) => (refocus ? backToReadAgain() : onLeave(false))}
        onCancel={backToReadAgain}
        onConfirm={chosen(reread.start)}
      />
    );
  }
  const readAgain = reread !== undefined && (
    <MenuItem
      disabled={reread.underway}
      focusOnOpen={turned === "reread-cancelled"}
      onChoose={() => setTurned("rereading")}
    >
      {say(reread.underway ? READING_AGAIN : READ_AGAIN)}
    </MenuItem>
  );
  if (entry.trash !== null) {
    return (
      <Popup opening={opening} role="menu" label={say(ITEM_ACTIONS)(title)} onLeave={onLeave}>
        <MenuItem onChoose={chosen(() => restoring(entry))}>{say(RESTORE)}</MenuItem>
        {readAgain}
        <div role="separator" />
        <DangerItem onChoose={() => setTurned("deleting")}>{say(ASK_DELETE)}</DangerItem>
      </Popup>
    );
  }
  const unmovable = moving?.unmovable;
  return (
    <Popup opening={opening} role="menu" label={say(ITEM_ACTIONS)(title)} onLeave={onLeave}>
      {candidate && release.state === "ready" && release.value && (
        <MenuItem onChoose={() => setTurned({ document: candidate, manual: false })}>
          {say(ASK_RELEASE)}
        </MenuItem>
      )}
      <div role="group" aria-label={say(MARKS)}>
        {(["later", "archive"] as const).map((mark) => (
          <MenuCheck
            key={mark}
            checked={entry.mark?.kind === mark}
            onChoose={chosen(() => toggleMark(entry, mark))}
          >
            {say(MARK_NAMES[mark])}
          </MenuCheck>
        ))}
      </div>
      <div role="separator" />
      {moving !== undefined && (
        <>
          {unmovable === undefined ? (
            <MenuItem onChoose={() => setTurned("placing")}>{say(MOVE_TO_FOLDER)}</MenuItem>
          ) : (
            <>
              <button
                type="button"
                role="menuitem"
                aria-disabled
                aria-describedby={noteId}
                tabIndex={-1}
              >
                {say(MOVE_TO_FOLDER)}
              </button>
              <p id={noteId} className="menu-note" dir="auto">
                {unmovable}
              </p>
            </>
          )}
          <div role="separator" />
        </>
      )}
      {works && (
        <MenuItem disabled={works.disabled} onChoose={chosen(works.act)}>
          {say(works.label)}
        </MenuItem>
      )}
      {entry.reading.kind === "read" && (
        <MenuItem onChoose={chosen(() =>
          downloadOfflineBook(entry.id).catch((error: unknown) => sayNotDone(notDone(error))),
        )}>
          {say(shownDocument !== undefined && shownDocument !== current
            ? { zh: "下载当前版本的离线阅读文件", en: "Download offline copy of the current revision" }
            : { zh: "下载离线阅读文件", en: "Download offline copy" })}
        </MenuItem>
      )}
      {readAgain}
      <DangerItem onChoose={chosen(() => trashing(entry))}>{say(MOVE_TO_TRASH)}</DangerItem>
    </Popup>
  );
}

// An item of a menu that removes something, in the colour of danger.
function DangerItem({ onChoose, children }: { onChoose: () => void; children: ReactNode }) {
  return (
    <button type="button" role="menuitem" className="danger" tabIndex={-1} onClick={onChoose}>
      {children}
    </button>
  );
}
