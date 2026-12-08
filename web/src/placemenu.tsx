import { useState } from "react";
import type { Folder } from "./client";
import { MOVE_TO_FOLDER } from "./commonwords";
import { FolderNameField, type NameDone } from "./foldername";
import { MenuItem, Popup, type Opening } from "./menu";
import { usePress, type Press } from "./pressing";
import { useWords, type Words } from "./words";

const NAMING_FOLDER: Words<(what: string) => string> = {
  zh: (what) => `把“${what}”移到新分类`,
  en: (what) => `Move “${what}” to a new folder`,
};
const MOVING_WHAT: Words<(what: string) => string> = {
  zh: (what) => `移动“${what}”`,
  en: (what) => `Move “${what}”`,
};
const FOLDER_CHOICES: Words = { zh: "移到分类", en: "Move to folder" };
const NEW_FOLDER: Words = { zh: "新建分类…", en: "New folder…" };
const OUT_OF_FOLDER: Words = { zh: "移出分类", en: "Move out of folder" };
const MOVING: Words = { zh: "正在移动…", en: "Moving…" };
const NOT_MOVED: Words = { zh: "没有移动：", en: "Not moved: " };

// The menu of a subscription or of a hand-added item that moves it, or of several subscriptions
// at once: to one of the folders, the one it is in marked; to a folder made here, whose name the
// menu asks for in its place; or out of the folder it is in. Several in different places have no
// folder marked, and are moved out of folders where any is in one. The menu stays open while the
// service is asked, and says there why it refused, so that another choice can be made.
export function PlaceMenu({
  opening,
  what,
  folders,
  current,
  onPlace,
  onMake,
  onLeave,
}: {
  opening: Opening;
  // What is moved, as the reader knows it.
  what: string;
  folders: Folder[];
  // The folder it is in, none (null), or, of several in different places, not one (undefined).
  current: string | null | undefined;
  onPlace: (folderId: string | null) => Promise<void>;
  onMake: (name: string) => Promise<Folder>;
  onLeave: (refocus: boolean) => void;
}) {
  const say = useWords();
  const [naming, setNaming] = useState(false);
  const placing = usePress();
  const asking = placing.press.state === "asking";

  function placeIn(folderId: string | null) {
    if (folderId === current) {
      onLeave(true);
      return;
    }
    placing.ask(
      () => onPlace(folderId),
      () => onLeave(true),
    );
  }

  // A folder made is moved into; a name given up closes the menu. The keyboard's leaving the field
  // for another place in the menu leaves the field as it is; a press outside closes the menu.
  function named(done: NameDone<Folder>) {
    if (done.kind === "answered") {
      placeIn(done.answer.id);
    } else if (done.kind === "given up") {
      onLeave(true);
    }
  }

  // While it asks for a new folder's name, the menu is a dialog, which holds a field and a press.
  if (naming) {
    return (
      <Popup
        key="naming"
        opening={opening}
        role="dialog"
        label={say(NAMING_FOLDER)(what)}
        onLeave={onLeave}
      >
        <FolderNameField asked={{ kind: "new" }} waiting={asking} onSend={onMake} onDone={named} />
        <PlacingSaid press={placing.press} />
      </Popup>
    );
  }
  return (
    <Popup opening={opening} role="menu" label={say(MOVING_WHAT)(what)} onLeave={onLeave}>
      <p className="menu-heading" aria-hidden="true">
        {say(MOVE_TO_FOLDER)}
      </p>
      <div role="group" aria-label={say(FOLDER_CHOICES)}>
        {folders.map((folder) => (
          <MenuItem
            key={folder.id}
            checked={folder.id === current}
            disabled={asking}
            onChoose={() => placeIn(folder.id)}
          >
            <span className="menu-name" dir="auto" title={folder.name}>
              {folder.name}
            </span>
          </MenuItem>
        ))}
        <MenuItem disabled={asking} onChoose={() => setNaming(true)}>
          {say(NEW_FOLDER)}
        </MenuItem>
      </div>
      {current !== null && (
        <>
          <div role="separator" />
          <MenuItem disabled={asking} onChoose={() => placeIn(null)}>
            {say(OUT_OF_FOLDER)}
          </MenuItem>
        </>
      )}
      <PlacingSaid press={placing.press} />
    </Popup>
  );
}

// What the menu says of a move: that it is under way, or why the service refused it.
function PlacingSaid({ press }: { press: Press }) {
  const say = useWords();
  if (press.state === "asking") {
    return (
      <p className="status" role="status">
        {say(MOVING)}
      </p>
    );
  }
  return press.state === "refused" ? (
    <p className="status failed" role="alert">
      {say(NOT_MOVED)}
      {press.reason}
    </p>
  ) : null;
}
