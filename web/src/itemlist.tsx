import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Adding, type ImportInto } from "./adding";
import type { ItemEntry } from "./client";
import { RETRY } from "./commonwords";
import { isNew, itemTitle, originLabel } from "./entry";
import { FlashesUnread, FlashPageLine } from "./flashview";
import type { Placer } from "./folders";
import { Interruption } from "./interruption";
import { ItemMenu } from "./itemmenu";
import { ItemRow } from "./itemrow";
import { keyboardIsNowhere, useKeyboardHolder } from "./keyboarding";
import { isMissing, isUnderway, useListFlashes, type ListFlashes } from "./listflashes";
import type { Loaded } from "./loading";
import type { Opening } from "./menu";
import { usePreferences } from "./preferences";
import type { ListView } from "./remembered";
import { followed } from "./sidebarselection";
import { trashLine } from "./trashing";
import { useWords, type Say, type Words } from "./words";

// Of an item a subscription brought, while the subscriptions are not read: whether it still
// follows its subscription, and so whether the service would take a move of it, is not known.
const FOLLOWING_UNKNOWN: Words = {
  zh: "订阅还没有读到，不知道它是否还跟着订阅；读到以后才能移动它。",
  en: "The subscriptions are not read yet, so whether it still follows its subscription is not known; it can be moved once they are read.",
};
// Of an item that follows its subscription, in no folder or in the subscription's folder.
const FOLLOWING: Words<(title: string) => string> = {
  zh: (title) => `跟着订阅“${title}”，不在分类里；要移动它，请移动订阅。`,
  en: (title) =>
    `It follows the subscription “${title}”, in no folder; to move it, move the subscription.`,
};
const FOLLOWING_IN_FOLDER: Words<(title: string, folder: string) => string> = {
  zh: (title, folder) => `跟着订阅“${title}”放在分类“${folder}”里；要移动它，请移动订阅。`,
  en: (title, folder) =>
    `It follows the subscription “${title}” in the folder “${folder}”; to move it, move the subscription.`,
};
// Of an item that follows its subscription: where it is, and how it moves.
export function followingSaid(say: Say, title: string, folder: string | undefined): string {
  return folder === undefined ? say(FOLLOWING)(title) : say(FOLLOWING_IN_FOLDER)(title, folder);
}

// The rows of the list not drawn yet.
const MORE: Words<(count: number) => string> = {
  zh: (count) => `还有 ${count} 篇…`,
  en: (count) => (count === 1 ? "1 more item…" : `${count} more items…`),
};
// How many rows are drawn at first, a window and more of them, and how many more each time the
// list is scrolled near the last drawn: a list of thousands is drawn as it is reached, so that
// it shows at once.
const ROWS_AT_A_TIME = 60;

// The rows drawn of a list, more as the last of them comes near; as many as at first again
// whenever the list shown is another.
function useRowsDrawn(total: number, listKey: string) {
  const [drawn, setDrawn] = useState({ listKey, count: ROWS_AT_A_TIME });
  const count = drawn.listKey === listKey ? drawn.count : ROWS_AT_A_TIME;
  const end = useRef<HTMLLIElement>(null);
  useEffect(() => {
    const element = end.current;
    if (element === null || count >= total) {
      return undefined;
    }
    const watcher = new IntersectionObserver(
      (seen) => {
        if (seen.some((each) => each.isIntersecting)) {
          setDrawn({ listKey, count: count + ROWS_AT_A_TIME });
        }
      },
      { rootMargin: "400px 0px" },
    );
    watcher.observe(element);
    return () => watcher.disconnect();
  }, [count, total, listKey]);
  return { count, end };
}

// The menu open of an item, and where it opened.
type MenuOpen = { entry: ItemEntry; opening: Opening };

// The flashes of the rows a list shows, in its flash view: of the items read in among them, each
// one's flash; the press that asks for one; and at the list's top, while 自动写快讯 is off, the
// line on the rows that have none.
export function useRowFlashes(
  entries: readonly ItemEntry[],
  view: ListView,
  resting: boolean,
): ListFlashes & {
  askOne: (itemId: string) => Promise<void>;
  missing: string[];
  underway: number;
  lineShown: boolean;
} {
  const readIds = useMemo(
    () => entries.filter((entry) => entry.reading.kind === "read").map((entry) => entry.id),
    [entries],
  );
  const listFlashes = useListFlashes(readIds, view, resting);
  const { flashes, ask } = listFlashes;
  const askOne = useCallback((itemId: string) => ask([itemId]), [ask]);
  const writable = entries.filter((entry) => entry.trash === null);
  const missing = writable.filter((entry) => isMissing(flashes.get(entry.id))).map((entry) => entry.id);
  const underway = writable.filter((entry) => isUnderway(flashes.get(entry.id))).length;
  const autoFlash = usePreferences()?.auto_flash;
  return {
    ...listFlashes,
    askOne,
    missing,
    underway,
    lineShown: view === "flashes" && autoFlash === false,
  };
}

// The row that holds the keyboard: its item, and whether on its link or on its ⋯.
type HeldRow = { itemId: string; control: "link" | "menu" };

function heldRowOf(element: Element): HeldRow | undefined {
  const itemId = element.closest<HTMLElement>("li[data-item]")?.dataset.item;
  return itemId === undefined
    ? undefined
    : { itemId, control: element.closest(".row-menu") === null ? "link" : "menu" };
}

// The items the selection lists, in the order the service gives them, each by its title and where
// it came from, a subscription by its title, or in the trash by when it was moved there and how
// many days it has left. Above them, where the selection takes them, adding by an address or a
// file. Each has its menu (itemmenu.tsx). A hand-added item can be moved between folders; an item
// that follows its subscription says so. A row that leaves the list with the keyboard in it, as
// one moved elsewhere or one of 新来源 seen, hands the keyboard to the row that stands in its
// place, or to the one before it at the end of the list, on the same control where that row has
// it; to the list's head where none is left.
export function ItemList({
  entries,
  listed,
  listKey,
  importable,
  importInto,
  emptyText,
  interrupted,
  refusal,
  selected,
  seen,
  present,
  subscriptionTitles,
  subscriptionFolders,
  placer,
  onImported,
  onEmptied,
  onRetry,
  onOpenFolder,
  now,
  view,
  resting,
}: {
  entries: Loaded<ItemEntry[]>;
  listed: ItemEntry[];
  // Names the list shown, so that the rows drawn start again when it changes.
  listKey: string;
  importable: boolean;
  importInto: ImportInto;
  emptyText: string;
  interrupted: boolean;
  // Why reading the list again failed, where the service said so.
  refusal: string | undefined;
  selected: string | undefined;
  seen: ReadonlySet<string>;
  // The subscriptions there are, which items that they brought follow; nothing while they are
  // not read.
  present: ReadonlySet<string> | undefined;
  subscriptionTitles: ReadonlyMap<string, string>;
  // The name of the folder each subscription is in, of those in one.
  subscriptionFolders: ReadonlyMap<string, string>;
  placer: Placer;
  onImported: (entry: ItemEntry) => void;
  // The last row has left the list with the keyboard in it.
  onEmptied: () => void;
  // Reads the list of items again, after a first reading that the service refused.
  onRetry: () => void;
  onOpenFolder: (folderId: string) => void;
  // The present, by which the trash's list tells the days each item has left.
  now?: Date;
  // What the list shows of each item, and whether the reading space is out of sight.
  view: ListView;
  resting: boolean;
}) {
  const say = useWords();
  const [menu, setMenu] = useState<MenuOpen>();
  const rows = useRowsDrawn(listed.length, listKey);
  const shownEntries = useMemo(() => listed.slice(0, rows.count), [listed, rows.count]);
  const rowFlashes = useRowFlashes(shownEntries, view, resting);
  const describedPrefix = useId();
  const list = useRef<HTMLUListElement>(null);
  const holder = useKeyboardHolder(list, heldRowOf);
  const drawnList = useRef(listed);

  useLayoutEffect(() => {
    const before = drawnList.current;
    drawnList.current = listed;
    const held = holder.current;
    if (held === undefined || !keyboardIsNowhere()) {
      return;
    }
    const at = before.findIndex((entry) => entry.id === held.itemId);
    const standing = listed.some((entry) => entry.id === held.itemId)
      ? held.itemId
      : at < 0
        ? undefined
        : listed[Math.min(at, listed.length - 1)]?.id;
    if (standing === undefined) {
      if (at >= 0) {
        onEmptied();
      }
      return;
    }
    const row = list.current?.querySelector(`li[data-item="${CSS.escape(standing)}"]`);
    const control =
      held.control === "menu" ? (row?.querySelector<HTMLElement>(".row-menu") ?? null) : null;
    (control ?? row?.querySelector<HTMLElement>("a"))?.focus();
  });

  // An item that a subscription brought is told by the subscription's title, and by its site
  // once the subscription is gone.
  function sourceName(entry: ItemEntry): string {
    if (entry.trash !== null && now !== undefined) {
      return trashLine(entry.trash, now, say);
    }
    return entry.origin.kind === "subscribed"
      ? (subscriptionTitles.get(entry.origin.subscription) ?? originLabel(entry.origin))
      : originLabel(entry.origin);
  }

  function followingText(subscription: string): string {
    return followingSaid(
      say,
      subscriptionTitles.get(subscription) ?? "",
      subscriptionFolders.get(subscription),
    );
  }

  // Why an item does not move by itself, where it does not: it follows its subscription, or a
  // subscription brought it and the subscriptions are not read to tell whether it follows it
  // still.
  function unmovableText(entry: ItemEntry): string | undefined {
    if (present === undefined) {
      return entry.origin.kind === "subscribed" ? say(FOLLOWING_UNKNOWN) : undefined;
    }
    const following = followed(entry, present);
    return following === undefined ? undefined : followingText(following);
  }

  const openMenu = useCallback(
    (entry: ItemEntry, opening: Opening) => setMenu({ entry, opening }),
    [],
  );

  const loaded = entries.state === "ready";
  const shown = shownEntries;
  return (
    <>
      <Adding
        shown={importable}
        importInto={importInto}
        placer={placer}
        onImported={onImported}
        onOpenFolder={onOpenFolder}
      />
      {entries.state === "failed" && (
        <p className="status failed">
          {entries.reason}
          <button onClick={onRetry}>{say(RETRY)}</button>
        </p>
      )}
      {interrupted && <Interruption refusal={refusal} />}
      {rowFlashes.unread !== undefined && (
        <FlashesUnread reason={rowFlashes.unread.reason} onRetry={rowFlashes.retry} />
      )}
      {loaded && listed.length === 0 && <p className="status">{emptyText}</p>}
      {rowFlashes.lineShown && (
        <FlashPageLine
          missing={rowFlashes.missing}
          underway={rowFlashes.underway}
          onAsk={rowFlashes.ask}
          onLeft={onEmptied}
        />
      )}
      {shown.length > 0 && (
        <ul ref={list} className="items">
          {shown.map((entry) => (
            <ItemRow
              key={entry.id}
              entry={entry}
              title={itemTitle(entry)}
              source={sourceName(entry)}
              fresh={isNew(entry, seen)}
              current={entry.id === selected}
              unmovable={unmovableText(entry)}
              describedId={`${describedPrefix}${entry.id}`}
              menuOpen={menu?.entry.id === entry.id}
              onMenu={openMenu}
              flash={rowFlashes.flashes.get(entry.id)}
              onFlash={rowFlashes.askOne}
            />
          ))}
          {rows.count < listed.length && (
            <li ref={rows.end} className="status more">
              {say(MORE)(listed.length - rows.count)}
            </li>
          )}
        </ul>
      )}
      {menu !== undefined && (
        <ItemMenu
          opening={menu.opening}
          entry={menu.entry}
          title={itemTitle(menu.entry)}
          moving={{ placer, unmovable: unmovableText(menu.entry) }}
          onLeave={(refocus) => {
            setMenu(undefined);
            if (refocus) {
              menu.opening.opener.focus({ preventScroll: true });
            }
          }}
        />
      )}
    </>
  );
}
