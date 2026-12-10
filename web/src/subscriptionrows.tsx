import { useLayoutEffect, useRef, type ReactNode } from "react";
import type { Folder, Subscription } from "./client";
import { subscriptionLink } from "./links";
import { shownAddress, standingOf } from "./subscriptionscope";
import {
  FRESH_LINK,
  STANDING_WORDS,
  TICK,
  folderSaid,
  freshLink,
  toldShort,
} from "./subscriptiontable";
import { Moment } from "./when";
import { useWords, type Words } from "./words";
import "./subscriptionrows.css";

const LIST: Words = { zh: "订阅", en: "Subscriptions" };
// How many entries a subscription has, and how many of its items are new.
const ENTRIES: Words<(count: number) => string> = {
  zh: (count) => `${count} 条`,
  en: (count) => (count === 1 ? "1 item" : `${count} items`),
};
const FRESH: Words<(count: number) => string> = {
  zh: (count) => `${count} 新`,
  en: (count) => `${count} new`,
};
// The height of the bar that acts on the subscriptions chosen, set on the document's root while it
// is drawn, for the room the list leaves under it.
const SELECT_BAR_HEIGHT = "--select-bar-height";

// One subscription's row on the phone: its name, over its address, over its folder, when it was
// last checked and how it stands, and how many entries it has; a link to its panel, a layer further
// in; and at its right how many of its items are new, a link that lists those in the reading tab.
// While several are chosen, the row is a tick that chooses it, and the count is said alone.
function SubscriptionRow({
  subscription,
  folder,
  ticked,
  selecting,
  now,
  onTick,
}: {
  subscription: Subscription;
  folder: string;
  ticked: boolean;
  selecting: boolean;
  now: Date;
  onTick: (subscriptionId: string) => void;
}) {
  const say = useWords();
  const { id, title, poll, unseen } = subscription;
  const standing = standingOf(subscription);
  const lines = (
    <span className="row-lines">
      <span className="row-name" dir="auto">
        {title}
      </span>
      <span className="row-address">{shownAddress(subscription.address)}</span>
      <span className="row-told">
        {folder !== "" && (
          <>
            <span dir="auto">{folder}</span>
            <span aria-hidden="true"> · </span>
          </>
        )}
        {poll.kind !== "underway" && (
          <>
            <Moment at={poll.at} told={toldShort(poll.at, now, say)} />
            <span aria-hidden="true"> · </span>
          </>
        )}
        <span className={`standing ${standing}`}>{say(STANDING_WORDS[standing])}</span>
        <span aria-hidden="true"> · </span>
        {say(ENTRIES)(subscription.postings)}
      </span>
    </span>
  );
  return (
    <li data-subscription={id} data-ticked={ticked || undefined}>
      {selecting ? (
        <label className="row-main">
          <input
            type="checkbox"
            checked={ticked}
            aria-label={say(TICK)(title)}
            onChange={() => onTick(id)}
          />
          {lines}
        </label>
      ) : (
        <a className="row-main" href={subscriptionLink(id)}>
          {lines}
        </a>
      )}
      {unseen > 0 &&
        (selecting ? (
          <span className="row-fresh">{say(FRESH)(unseen)}</span>
        ) : (
          <a className="row-fresh" href={freshLink(id)} aria-label={say(FRESH_LINK)(unseen, title)}>
            {say(FRESH)(unseen)}
          </a>
        ))}
    </li>
  );
}

// The subscriptions a scope holds, narrowed by the filter, as the phone's second layer of the
// subscriptions tab lists them: a row each, in the order the table has them, and while several are
// chosen a tick on each.
export function SubscriptionRows({
  shown,
  folders,
  ticked,
  selecting,
  now,
  onTick,
}: {
  shown: Subscription[];
  // The folders, once they are read.
  folders: Folder[] | undefined;
  ticked: ReadonlySet<string>;
  selecting: boolean;
  now: Date;
  onTick: (subscriptionId: string) => void;
}) {
  const say = useWords();
  const folderNames =
    folders === undefined ? undefined : new Map(folders.map((folder) => [folder.id, folder.name]));
  return (
    <ul className="subscription-rows" aria-label={say(LIST)} data-selecting={selecting || undefined}>
      {shown.map((subscription) => (
        <SubscriptionRow
          key={subscription.id}
          subscription={subscription}
          folder={folderSaid(subscription, folderNames, say)}
          ticked={ticked.has(subscription.id)}
          selecting={selecting}
          now={now}
          onTick={onTick}
        />
      ))}
    </ul>
  );
}

// The bar at the window's foot, in the tab bar's place, that acts on the subscriptions chosen; its
// height, with the room it leaves for the home indicator, is told to the document's root while it
// is drawn.
export function SelectBar({ children }: { children: ReactNode }) {
  const bar = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const root = document.documentElement.style;
    const measured = bar.current;
    if (measured === null) {
      return undefined;
    }
    const tell = () => root.setProperty(SELECT_BAR_HEIGHT, `${measured.offsetHeight}px`);
    tell();
    const resized = new ResizeObserver(tell);
    resized.observe(measured);
    return () => {
      resized.disconnect();
      root.removeProperty(SELECT_BAR_HEIGHT);
    };
  }, []);
  return (
    <div ref={bar} className="select-bar">
      {children}
    </div>
  );
}
