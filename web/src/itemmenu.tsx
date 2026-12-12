import { useId, useState, type ReactNode } from "react";
import { canReleaseSource, downloadOfflineBook, releaseSource, type ItemEntry, type MarkKind } from "./client";
import { MOVE_TO_FOLDER } from "./commonwords";
import type { Placer } from "./folders";
import { useLoaded } from "./loading";
import { MenuItem, Popup, type Opening } from "./menu";
import type { WorkAction } from "./pdfworks";
import { PlaceMenu } from "./placemenu";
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
  const [turned, setTurned] = useState<"placing" | "deleting" | "rereading" | "reread-cancelled">();
  const noteId = useId();

  function chosen(act: () => void): () => void {
    return () => {
      onLeave(true);
      act();
    };
  }

  const current = entry.reading.kind === "read" ? entry.reading.document : undefined;
  const document = shownDocument ?? current;
  const candidate = document === current && entry.trash === null && entry.origin.kind !== "upload"
    ? document : undefined;
  const release = useLoaded(
    () => candidate ? canReleaseSource(entry.id, candidate) : Promise.resolve(false),
    candidate ?? "",
  );

  function releaseOriginal(): void {
    if (!candidate || release.state !== "ready" || !release.value) return;
    const address = window.prompt(say({
      zh: "输入已保存此来源的 Wayback 存档地址。验证内容完全一致后，将释放本地原件并保留全文和笔记。",
      en: "Enter a dated Wayback capture of this source. Once its bytes are verified, the local original will be released. Your text and notes will stay.",
    }));
    if (!address?.trim()) return;
    releaseSource(entry.id, candidate, address.trim())
      .then(() => window.location.reload())
      .catch((error: unknown) => sayNotDone(notDone(error)));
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
      {release.state === "ready" && release.value && (
          <MenuItem onChoose={chosen(releaseOriginal)}>
            {say({ zh: "验证存档并释放原件…", en: "Verify archive and release original…" })}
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
