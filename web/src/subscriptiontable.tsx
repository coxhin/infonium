import {
  useLayoutEffect,
  useRef,
  type KeyboardEvent,
  type MouseEvent,
  type RefObject,
} from "react";
import type { Folder, Subscription } from "./client";
import { keyboardIsNowhere, useKeyboardHolder } from "./keyboarding";
import { addressLink, subscriptionLink } from "./links";
import { FOLLOWS, FOLLOWS_NAMES } from "./subscriptioncontrols";
import { shownAddress, standingOf, type Standing } from "./subscriptionscope";
import { CLOCK, DAY_OF_ANOTHER_YEAR, DAY_OF_THIS_YEAR, Moment } from "./when";
import { useWords, type Say, type Words } from "./words";
import "./heard.css";
import "./subscriptiontable.css";

const TABLE: Words = { zh: "订阅", en: "Subscriptions" };
const NAME: Words = { zh: "名称", en: "Name" };
const FOLDER: Words = { zh: "分类", en: "Folder" };
const UNFILED: Words = { zh: "未分类", en: "Unfiled" };
const LAST_CHECK: Words = { zh: "上次检查", en: "Last check" };
const ENTRIES: Words = { zh: "条目", en: "Items" };
const FRESH: Words = { zh: "新来源", en: "New" };
export const STANDING_WORDS: Record<Standing, Words> = {
  checking: { zh: "检查中…", en: "Checking…" },
  paused: { zh: "已暂停", en: "Paused" },
  failed: { zh: "检查失败", en: "Check failed" },
  fine: { zh: "正常", en: "OK" },
};
export const TICK: Words<(title: string) => string> = {
  zh: (title) => `选中“${title}”`,
  en: (title) => `Select “${title}”`,
};
const TICK_ALL: Words = { zh: "选中显示的全部订阅", en: "Select every subscription shown" };
export const FRESH_LINK: Words<(count: number, title: string) => string> = {
  zh: (count, title) => `在阅读空间看“${title}”的 ${count} 篇新来源`,
  en: (count, title) =>
    `See the ${count === 1 ? "new item" : `${count} new items`} of “${title}” in Read`,
};

// When a check was, as short as a cell of the table holds: the time of day for today, else the
// day; the whole of it on hover.
export function toldShort(at: string, now: Date, say: Say): string {
  const date = new Date(Math.min(Date.parse(at), now.getTime()));
  if (date.toDateString() === now.toDateString()) {
    return say(CLOCK).format(date);
  }
  return date.getFullYear() === now.getFullYear()
    ? say(DAY_OF_THIS_YEAR).format(date)
    : say(DAY_OF_ANOTHER_YEAR).format(date);
}

// The link that lists a subscription's new items alone in the reading space.
export function freshLink(subscriptionId: string): string {
  return addressLink({ page: "read", place: { kind: "fresh", subscriptionId } });
}

// The row a part of the table that holds the keyboard stands in, by its subscription; or the
// table's head.
function heldRowOf(element: Element): string | undefined {
  return element.closest<HTMLElement>("tr[data-subscription]")?.dataset.subscription ?? "";
}

// A press on a row anywhere but on what it holds that answers a press itself opens the row's
// panel, as its name does.
function pressRow(event: MouseEvent<HTMLTableRowElement>, subscriptionId: string): void {
  const target = event.target;
  if (target instanceof Element && target.closest("a, button, input, label, select") !== null) {
    return;
  }
  location.hash = subscriptionLink(subscriptionId);
}

// What a row says under 分类: the name of the folder its subscription is in, 未分类 where that is
// none the page knows, and nothing until the folders are read.
export function folderSaid(
  subscription: Subscription,
  folderNames: ReadonlyMap<string, string> | undefined,
  say: Say,
): string {
  if (folderNames === undefined) {
    return "";
  }
  const name = subscription.folder === null ? undefined : folderNames.get(subscription.folder);
  return name ?? say(UNFILED);
}

// One subscription's row: its tick, its name over its address, which opens its panel, its folder,
// how it follows its feed, its last check and how it stands, how many entries it has, and how
// many of its items are new, which lists those in the reading space.
function SubscriptionRow({
  subscription,
  folder,
  ticked,
  open,
  now,
  onTick,
}: {
  subscription: Subscription;
  folder: string;
  ticked: boolean;
  open: boolean;
  now: Date;
  onTick: (subscriptionId: string) => void;
}) {
  const say = useWords();
  const { id, title, poll, unseen } = subscription;
  const standing = standingOf(subscription);

  // Space ticks the row from its name, as it ticks it from its tick.
  function onNameKey(event: KeyboardEvent<HTMLAnchorElement>) {
    if (event.key === " ") {
      event.preventDefault();
      onTick(id);
    }
  }

  return (
    <tr
      data-subscription={id}
      data-ticked={ticked || undefined}
      data-open={open || undefined}
      onClick={(event) => pressRow(event, id)}
    >
      <td className="col-tick">
        <label>
          <input
            type="checkbox"
            checked={ticked}
            aria-label={say(TICK)(title)}
            onChange={() => onTick(id)}
          />
        </label>
      </td>
      <td className="col-name">
        <a
          href={subscriptionLink(id)}
          aria-current={open ? "true" : undefined}
          title={title}
          onKeyDown={onNameKey}
        >
          <span className="subscription-name" dir="auto">
            {title}
          </span>
          <span className="subscription-address">{shownAddress(subscription.address)}</span>
        </a>
      </td>
      <td className="col-folder" dir="auto">
        {folder}
      </td>
      <td className="col-follows">{say(FOLLOWS_NAMES[subscription.follows])}</td>
      <td className="col-checked">
        {poll.kind !== "underway" && (
          <>
            <Moment at={poll.at} told={toldShort(poll.at, now, say)} />
            <span aria-hidden="true"> · </span>
          </>
        )}
        <span className={`standing ${standing}`}>{say(STANDING_WORDS[standing])}</span>
      </td>
      <td className="col-entries">{subscription.postings}</td>
      <td className="col-fresh">
        {unseen > 0 ? (
          <a href={freshLink(id)} aria-label={say(FRESH_LINK)(unseen, title)}>
            {unseen}
          </a>
        ) : (
          unseen
        )}
      </td>
    </tr>
  );
}

// The subscriptions a scope holds, narrowed by what is typed in the filter, as a table, in the
// order the reading space's sidebar stands them. Each row can be ticked, by its tick, by Space on
// its name or, all of those shown at once, by the tick in the table's head; its name opens its
// panel, and so does a press anywhere else on it but on what answers a press itself. The row whose
// panel is open is marked; while a panel is open, the table leaves out how each follows its feed
// (subscriptiontable.css). A row that leaves the table with the keyboard in it, as one moved out
// of the folder shown or removed, hands the keyboard to the row that stands in its place, or the
// one before it at the end; to the head's tick where none is left.
export function SubscriptionTable({
  shown,
  folders,
  ticked,
  open,
  now,
  headTick,
  onTick,
  onTickAll,
}: {
  shown: Subscription[];
  // The folders, once they are read.
  folders: Folder[] | undefined;
  ticked: ReadonlySet<string>;
  open: string | undefined;
  now: Date;
  headTick: RefObject<HTMLInputElement | null>;
  onTick: (subscriptionId: string) => void;
  onTickAll: (tick: boolean) => void;
}) {
  const say = useWords();
  const table = useRef<HTMLTableElement>(null);
  const holder = useKeyboardHolder(table, heldRowOf);
  const drawn = useRef(shown);
  const tickedShown = shown.filter((subscription) => ticked.has(subscription.id)).length;
  const all = shown.length > 0 && tickedShown === shown.length;
  const folderNames =
    folders === undefined ? undefined : new Map(folders.map((folder) => [folder.id, folder.name]));

  useLayoutEffect(() => {
    if (headTick.current !== null) {
      headTick.current.indeterminate = tickedShown > 0 && !all;
    }
  });

  useLayoutEffect(() => {
    const before = drawn.current;
    drawn.current = shown;
    const held = holder.current;
    if (held === undefined || !keyboardIsNowhere()) {
      return;
    }
    const at = before.findIndex((subscription) => subscription.id === held);
    const standing = shown.some((subscription) => subscription.id === held)
      ? held
      : at < 0
        ? undefined
        : shown[Math.min(at, shown.length - 1)]?.id;
    const row =
      standing === undefined
        ? null
        : table.current?.querySelector(`tr[data-subscription="${CSS.escape(standing)}"]`);
    (row?.querySelector<HTMLElement>(".col-name a") ?? headTick.current)?.focus();
  });

  return (
    <table
      ref={table}
      className="subscription-table"
      aria-label={say(TABLE)}
    >
      <thead>
        <tr>
          <th className="col-tick" scope="col">
            <label>
              <input
                ref={headTick}
                type="checkbox"
                checked={all}
                disabled={shown.length === 0}
                aria-label={say(TICK_ALL)}
                onChange={() => onTickAll(!all)}
              />
            </label>
          </th>
          <th className="col-name" scope="col">
            {say(NAME)}
          </th>
          <th className="col-folder" scope="col">
            {say(FOLDER)}
          </th>
          <th className="col-follows" scope="col">
            {say(FOLLOWS)}
          </th>
          <th className="col-checked" scope="col">
            {say(LAST_CHECK)}
          </th>
          <th className="col-entries" scope="col">
            {say(ENTRIES)}
          </th>
          <th className="col-fresh" scope="col">
            {say(FRESH)}
          </th>
        </tr>
      </thead>
      <tbody>
        {shown.map((subscription) => (
          <SubscriptionRow
            key={subscription.id}
            subscription={subscription}
            folder={folderSaid(subscription, folderNames, say)}
            ticked={ticked.has(subscription.id)}
            open={subscription.id === open}
            now={now}
            onTick={onTick}
          />
        ))}
      </tbody>
    </table>
  );
}
