import { memo, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import type { Flash, ItemEntry } from "./client";
import { MOVE_TO_FOLDER } from "./commonwords";
import { endDrag, startDrag } from "./dragging";
import { FlashLine, FlashText } from "./flashview";
import { itemLink } from "./links";
import { MediaIcon, MediaTag, NO_MEDIA_NAME } from "./mediaicon";
import { isMenuKey, openingAt, openingOfContextMenu, type Opening } from "./menu";
import { NewDot, NewHeard } from "./newmarks";
import { RowMenu } from "./rowmenu";
import { ITEM_MEDIA_NAMES } from "./sidebarselection";
import { Moment } from "./when";
import { useWords, type Words } from "./words";
import "./heard.css";

const ATTEMPT_NOTES: Record<ItemEntry["reading"]["attempt"]["kind"], Words> = {
  underway: { zh: " · 读取中…", en: " · Reading…" },
  settled: { zh: "", en: "" },
  failed: { zh: " · 读取失败", en: " · Reading failed" },
};
const MOVE: Words<(title: string) => string> = {
  zh: (title) => `移动“${title}”…`,
  en: (title) => `Move “${title}”…`,
};

// How long the pointer rests on a title, in milliseconds, before it is found whether the title's
// end shows: less than a browser waits before it shows what is on hover, and longer than a title
// is under the pointer while the list is scrolled, as finding it has the page laid out at once.
const POINTER_RESTS_MS = 150;

// Whether the end of a title is out of sight under the pointer: cut where its box ends, or under
// its row's ⋯.
function isEndHidden(box: HTMLElement): boolean {
  const words = document.createRange();
  words.selectNodeContents(box);
  const menu = box.closest("li")?.querySelector(".row-menu")?.getBoundingClientRect();
  return (
    box.scrollWidth > box.clientWidth ||
    box.scrollHeight > box.clientHeight ||
    (menu !== undefined && words.getBoundingClientRect().right > menu.left)
  );
}

// An item's title, cut where it is longer than its row. The whole of it is on hover where its end
// is out of sight, with what the rest of the row tells on hover under it, which a title of the
// words' own would hide.
function ItemTitle({
  whole,
  rowTells,
  children,
}: {
  whole: string;
  rowTells: string | undefined;
  children: ReactNode;
}) {
  const [endHidden, setEndHidden] = useState(false);
  const resting = useRef<ReturnType<typeof setTimeout>>(undefined);
  const told = rowTells === undefined ? whole : `${whole}\n${rowTells}`;
  return (
    <span
      className="item-title"
      dir="auto"
      title={endHidden ? told : undefined}
      onPointerEnter={({ currentTarget: box }) => {
        resting.current = setTimeout(() => setEndHidden(isEndHidden(box)), POINTER_RESTS_MS);
      }}
      onPointerLeave={() => clearTimeout(resting.current)}
    >
      {children}
    </span>
  );
}

// The row of an item: the sign of its media, its title, and under that where it came from, when,
// where the list knows it, how a reading of it stands where that is not done, and its media again
// as a tag; in a list's flash view, under those its flash, or how its flash stands with the press
// that asks for it (flashview.tsx). A hand-added item can be moved between folders by the row's ⋯,
// by the pointer's other button on the row, or by dragging it onto the sidebar; of any other the
// row says why it does not move. Drawn again only when its own values change, so that a list of
// thousands is not drawn again as more of it is.
export const ItemRow = memo(function ItemRow({
  entry,
  title,
  source,
  fresh,
  current,
  unmovable,
  describedId,
  menuOpen,
  onMenu,
  published,
  posting,
  flash,
  onFlash,
}: {
  entry: ItemEntry;
  title: string;
  source: string;
  fresh: boolean;
  // Whether the item is the one open in the reader.
  current: boolean;
  // Why the item does not move by itself, where it does not.
  unmovable: string | undefined;
  describedId: string;
  menuOpen: boolean;
  onMenu: (entry: ItemEntry, opening: Opening) => void;
  // When it came out, and that told as the list tells it, where the list knows it: a
  // subscription's list, from its feed.
  published?: { at: string; told: string } | undefined;
  // Its entry's number in the subscription's list it stands in.
  posting?: number | undefined;
  // Its flash, in a list's flash view, and what asks for it.
  flash?: Flash | undefined;
  onFlash?: ((itemId: string) => Promise<void>) | undefined;
}) {
  const say = useWords();
  const movable = unmovable === undefined;
  const { attempt } = entry.reading;

  function onKeyDown(event: KeyboardEvent<HTMLAnchorElement>) {
    if (movable && isMenuKey(event)) {
      event.preventDefault();
      onMenu(entry, openingAt(event.currentTarget));
    }
  }

  function onContextMenu(event: MouseEvent<HTMLAnchorElement>) {
    if (movable) {
      event.preventDefault();
      onMenu(entry, openingOfContextMenu(event.currentTarget, event.clientX, event.clientY));
    }
  }

  return (
    <li
      data-item={entry.id}
      data-posting={posting}
      className={movable ? "has-menu" : undefined}
    >
      <a
        href={itemLink(entry.id)}
        className={fresh ? "new" : undefined}
        aria-current={current}
        draggable={movable}
        title={unmovable}
        aria-describedby={movable ? undefined : describedId}
        onDragStart={(event) =>
          movable && startDrag(event, { kind: "item", id: entry.id, folder: entry.folder })
        }
        onDragEnd={endDrag}
        onKeyDown={onKeyDown}
        onContextMenu={onContextMenu}
      >
        <MediaIcon
          media={entry.media ?? "none"}
          heardAs={say(entry.media === null ? NO_MEDIA_NAME : ITEM_MEDIA_NAMES[entry.media])}
        />
        <span className="item-text">
          <ItemTitle whole={title} rowTells={unmovable}>
            {fresh && <NewDot />}
            {title}
            {fresh && <NewHeard />}
          </ItemTitle>
          <small>
            <span className="source" dir="auto" title={source}>
              {source}
            </span>
            {published !== undefined && (
              <span className="when">
                {" · "}
                <Moment at={published.at} told={published.told} />
              </span>
            )}
            <span className={attempt.kind === "failed" ? "attempt failed" : "attempt"}>
              {say(ATTEMPT_NOTES[attempt.kind])}
            </span>
            {entry.media !== null && <MediaTag media={entry.media} />}
          </small>
          {flash?.kind === "written" && <FlashText statements={flash.statements} />}
        </span>
      </a>
      {movable ? (
        <RowMenu
          label={say(MOVE)(title)}
          title={say(MOVE_TO_FOLDER)}
          open={menuOpen}
          onPress={(event) => onMenu(entry, openingAt(event.currentTarget))}
        />
      ) : (
        <span id={describedId} className="heard">
          {unmovable}
        </span>
      )}
      {flash !== undefined && flash.kind !== "written" && onFlash !== undefined && (
        <FlashLine itemId={entry.id} flash={flash} onAsk={onFlash} />
      )}
    </li>
  );
});
