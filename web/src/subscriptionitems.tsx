import { useCallback, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ItemEntry, Posting, Subscription } from "./client";
import { isNew, itemTitle, originLabel } from "./entry";
import { FlashesUnread, FlashPageLine } from "./flashview";
import type { Placer } from "./folders";
import { followingSaid, useRowFlashes } from "./itemlist";
import { ItemMenu } from "./itemmenu";
import { ItemRow } from "./itemrow";
import { keyboardIsNowhere, useKeyboardHolder } from "./keyboarding";
import type { Opening } from "./menu";
import { NO_POSTINGS, OlderPostings, POSTINGS, PostingRow } from "./postinglist";
import type { ListView } from "./remembered";
import { followed } from "./sidebarselection";
import type { OlderReading } from "./subscriptionstate";
import { toldDay, useNow } from "./when";
import { useWords, type Words } from "./words";
import "./subscriptionitems.css";

const ALL_IN_TRASH: Words = {
  zh: "这里列出的条目都在回收站里。",
  en: "Every item listed here is in the trash.",
};

// Whether an entry's item is in the trash, which leaves the subscription's list.
function isTrashed(posting: Posting): boolean {
  return posting.admission.kind === "admitted" && posting.admission.item.trash !== null;
}

// An entry the feed lists that was read into the library, as the item it became.
function readItem(posting: Posting): ItemEntry | undefined {
  const { admission } = posting;
  return admission.kind === "admitted" && admission.item.reading.kind === "read"
    ? admission.item
    : undefined;
}

// The entry whose row holds the keyboard, by its number.
function heldPostingOf(element: Element): number | undefined {
  const number = element.closest<HTMLElement>("li[data-posting]")?.dataset.posting;
  return number === undefined ? undefined : Number(number);
}

// The row of the entry of that number, or where it left the list, as one whose item was moved to
// the trash, the row that stands in its place, the next older one, or the last.
function rowOrNext(list: HTMLElement, number: number): HTMLElement | undefined {
  const rows = [...list.querySelectorAll<HTMLElement>("li[data-posting]")];
  return rows.find((row) => Number(row.dataset.posting) <= number) ?? rows.at(-1);
}

// The menu open of an item, and where it opened.
type MenuOpen = { entry: ItemEntry; opening: Opening };

// What a subscription brought, as its list in the reading space shows it: its entries, the newest
// first as its feed lists them, older ones by 载入更早的. An entry read into the library is the item
// it became, in the row a folder's list draws it with, which tells when the entry came out; one not
// read yet, or whose item was deleted for good, stays its entry, grey, with 读取 or 重试
// (postinglist.tsx); one whose item is in the trash is left out, as it is of every list but the
// trash's. An item the subscription brought follows it and moves with it, as in any list; one the
// library held before the feed listed it is hand-added, and moves by its ⋯, which marks every
// item and moves it to the trash. A row that changes its form, as an entry read at the reader's
// word once its reading is done, keeps the keyboard.
export function SubscriptionItems({
  subscription,
  postings,
  subscriptionTitles,
  subscriptionFolders,
  selected,
  seen,
  present,
  placer,
  older,
  onOlder,
  onPosting,
  view,
  resting,
  onFlashLineLeft,
}: {
  subscription: Subscription;
  postings: Posting[];
  subscriptionTitles: ReadonlyMap<string, string>;
  // The name of the folder each subscription is in, of those in one.
  subscriptionFolders: ReadonlyMap<string, string>;
  selected: string | undefined;
  seen: ReadonlySet<string>;
  present: ReadonlySet<string>;
  placer: Placer;
  older: OlderReading;
  onOlder: () => void;
  onPosting: (posting: Posting) => void;
  // What the list shows of each item, and whether the reading space is out of sight.
  view: ListView;
  resting: boolean;
  // The line over the list on the rows with no flash is gone while the keyboard was in it.
  onFlashLineLeft: () => void;
}) {
  const say = useWords();
  const now = useNow();
  const [menu, setMenu] = useState<MenuOpen>();
  const describedPrefix = useId();
  const list = useRef<HTMLUListElement>(null);
  const holder = useKeyboardHolder(list, heldPostingOf);

  useLayoutEffect(() => {
    const held = holder.current;
    if (held === undefined || !keyboardIsNowhere()) {
      return;
    }
    const row = list.current === null ? undefined : rowOrNext(list.current, held);
    (row?.querySelector<HTMLElement>(":scope > a") ?? row)?.focus({ preventScroll: true });
  });

  const openMenu = useCallback(
    (entry: ItemEntry, opening: Opening) => setMenu({ entry, opening }),
    [],
  );
  const items = useMemo(
    () => postings.filter((posting) => !isTrashed(posting)).flatMap((posting) => readItem(posting) ?? []),
    [postings],
  );
  const rowFlashes = useRowFlashes(items, view, resting);

  // When each entry came out, as its row tells it: the same from one drawing to the next while what
  // it tells stays the same, so that a row is drawn again only where its own values change.
  const toldDays = postings.map((posting) =>
    posting.published === null ? undefined : toldDay(posting.published, now, say),
  );
  const toldKey = toldDays.join("|");
  const published = useMemo(
    () =>
      new Map(
        postings.flatMap((posting, at) => {
          const told = toldDays[at];
          return posting.published === null || told === undefined
            ? []
            : [[posting.number, { at: posting.published, told }] as const];
        }),
      ),
    [postings, toldKey],
  );

  if (postings.length === 0) {
    return <p className="status">{say(NO_POSTINGS)}</p>;
  }
  const shown = postings.filter((posting) => !isTrashed(posting));

  // An item is told by the subscription that brought it, as in any list, and by its site once
  // that subscription is gone.
  function sourceName(entry: ItemEntry): string {
    return entry.origin.kind === "subscribed"
      ? (subscriptionTitles.get(entry.origin.subscription) ?? originLabel(entry.origin))
      : originLabel(entry.origin);
  }

  // Why an item does not move by itself, where it follows a subscription.
  function unmovableText(entry: ItemEntry): string | undefined {
    const following = followed(entry, present);
    return following === undefined
      ? undefined
      : followingSaid(
          say,
          subscriptionTitles.get(following) ?? "",
          subscriptionFolders.get(following),
        );
  }

  return (
    <>
      {shown.length === 0 && <p className="status">{say(ALL_IN_TRASH)}</p>}
      {rowFlashes.unread !== undefined && (
        <FlashesUnread reason={rowFlashes.unread.reason} onRetry={rowFlashes.retry} />
      )}
      {rowFlashes.lineShown && (
        <FlashPageLine
          missing={rowFlashes.missing}
          underway={rowFlashes.underway}
          onAsk={rowFlashes.ask}
          onLeft={onFlashLineLeft}
        />
      )}
      <ul ref={list} className="items postings subscription-items" aria-label={say(POSTINGS)}>
        {shown.map((posting) => {
          const item = readItem(posting);
          return item === undefined ? (
            <PostingRow
              key={posting.number}
              subscriptionId={subscription.id}
              posting={posting}
              selected={selected}
              seen={seen}
              now={now}
              onPosting={onPosting}
            />
          ) : (
            <ItemRow
              key={posting.number}
              entry={item}
              title={itemTitle(item)}
              source={sourceName(item)}
              fresh={isNew(item, seen)}
              current={item.id === selected}
              unmovable={unmovableText(item)}
              describedId={`${describedPrefix}${posting.number}`}
              menuOpen={menu?.entry.id === item.id}
              onMenu={openMenu}
              published={published.get(posting.number)}
              posting={posting.number}
              flash={rowFlashes.flashes.get(item.id)}
              onFlash={rowFlashes.askOne}
            />
          );
        })}
      </ul>
      <OlderPostings
        left={subscription.postings - postings.length}
        older={older}
        onOlder={onOlder}
      />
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
