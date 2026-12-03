import { useState } from "react";
import type { Folder } from "./client";
import type { Held } from "./folders";
import { MenuItem, Popup, type Opening } from "./menu";
import { usePress } from "./pressing";
import { useWords, type Say, type Words } from "./words";

const SUBSCRIPTIONS: Words<(count: number) => string> = {
  zh: (count) => `${count} 个订阅`,
  en: (count) => (count === 1 ? "1 subscription" : `${count} subscriptions`),
};
const ADDED_ITEMS: Words<(count: number) => string> = {
  zh: (count) => `${count} 篇手动添加的文章`,
  en: (count) => (count === 1 ? "1 item you added" : `${count} items you added`),
};
const PARTS_APART: Words = { zh: "和 ", en: " and " };
// The question asked before dissolving a folder, which says what stays.
const DISSOLVE_EMPTY: Words<(name: string) => string> = {
  zh: (name) => `解散分类“${name}”？它是空的。`,
  en: (name) => `Dissolve the folder “${name}”? It is empty.`,
};
const DISSOLVE_HOLDING: Words<(name: string, held: string) => string> = {
  zh: (name, held) => `解散分类“${name}”？其中的 ${held}都会留下，只是不再属于任何分类。`,
  en: (name, held) => `Dissolve the folder “${name}”? Its ${held} will stay, in no folder.`,
};
const FOLDER: Words<(name: string) => string> = {
  zh: (name) => `分类“${name}”`,
  en: (name) => `Folder “${name}”`,
};
const RENAME: Words = { zh: "重命名", en: "Rename" };
const ASK_DISSOLVE: Words = { zh: "解散分类…", en: "Dissolve folder…" };
const DISSOLVE_FOLDER: Words = { zh: "解散分类", en: "Dissolve folder" };
const DISSOLVING: Words = { zh: "正在解散…", en: "Dissolving…" };
const DISSOLVE: Words = { zh: "解散", en: "Dissolve" };
const KEEP: Words = { zh: "保留", en: "Keep" };
const NOT_DISSOLVED: Words = { zh: "没有解散：", en: "Not dissolved: " };

function heldText(folder: Folder, held: Held, say: Say): string {
  const parts = [
    held.subscriptions > 0 ? say(SUBSCRIPTIONS)(held.subscriptions) : undefined,
    held.items > 0 ? say(ADDED_ITEMS)(held.items) : undefined,
  ].filter((part) => part !== undefined);
  return parts.length === 0
    ? say(DISSOLVE_EMPTY)(folder.name)
    : say(DISSOLVE_HOLDING)(folder.name, parts.join(say(PARTS_APART)));
}

// A folder's menu: renaming it, which the sidebar does in the folder's place, and dissolving
// it, asked once more in the menu's place with what stays. A refusal is said in the question,
// which stays for another try.
export function FolderMenu({
  opening,
  folder,
  held,
  onRename,
  onDissolve,
  onLeave,
}: {
  opening: Opening;
  folder: Folder;
  held: Held;
  onRename: () => void;
  onDissolve: () => Promise<void>;
  onLeave: (refocus: boolean) => void;
}) {
  const say = useWords();
  const [asking, setAsking] = useState(false);
  const { press, ask } = usePress();
  if (!asking) {
    return (
      <Popup opening={opening} role="menu" label={say(FOLDER)(folder.name)} onLeave={onLeave}>
        <MenuItem onChoose={onRename}>{say(RENAME)}</MenuItem>
        <MenuItem onChoose={() => setAsking(true)}>{say(ASK_DISSOLVE)}</MenuItem>
      </Popup>
    );
  }
  const waiting = press.state === "asking";
  return (
    <Popup
      key="question"
      opening={opening}
      role="dialog"
      label={say(DISSOLVE_FOLDER)}
      onLeave={onLeave}
    >
      <p>{heldText(folder, held, say)}</p>
      <div className="choices">
        <button
          className="danger"
          aria-disabled={waiting}
          onClick={() => ask(onDissolve, () => onLeave(true))}
        >
          {say(waiting ? DISSOLVING : DISSOLVE)}
        </button>
        <button className="quiet" data-autofocus onClick={() => onLeave(true)}>
          {say(KEEP)}
        </button>
      </div>
      {press.state === "refused" && (
        <p className="status failed" role="alert">
          {say(NOT_DISSOLVED)}
          {press.reason}
        </p>
      )}
    </Popup>
  );
}
