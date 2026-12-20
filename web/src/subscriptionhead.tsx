import type { ReactNode, RefObject } from "react";
import { seeSubscription, type Subscription } from "./client";
import { ListViewSwitch } from "./flashview";
import { subscriptionLink } from "./links";
import { MenuItem, Popup, useToggled } from "./menu";
import { pageReason } from "./pagefeed";
import { usePress, type Press } from "./pressing";
import type { ListView } from "./remembered";
import { CHECK_NOW, CHECKING, Refusal } from "./subscriptioncontrols";
import { Moment, toldAhead, toldPast } from "./when";
import { useWords, type Words } from "./words";
import "./heard.css";

const NEW_TAB: Words = { zh: "（在新标签页打开网站）", en: " (opens the site in a new tab)" };
// How many entries the subscription has, and how many of its items are new.
const ENTRIES: Words<(entries: number, fresh: number) => string> = {
  zh: (entries, fresh) => (fresh > 0 ? `${entries} 条 · ${fresh} 篇新` : `${entries} 条`),
  en: (entries, fresh) =>
    (entries === 1 ? "1 item" : `${entries} items`) + (fresh > 0 ? ` · ${fresh} new` : ""),
};
// How many new items are listed, where the list holds them alone; that they are being read; or
// nothing of them, where they could not be read.
const FRESH_LISTED: Words<(count: number) => string> = {
  zh: (count) => `只列新来源 · ${count} 篇`,
  en: (count) => `New items only · ${count}`,
};
const FRESH_READING: Words = { zh: "只列新来源 · 正在读取…", en: "New items only · Reading…" };
const FRESH_UNREAD: Words = { zh: "只列新来源", en: "New items only" };
const LIST_ALL: Words = { zh: "列出全部", en: "List all" };

// How many new items a list of them alone holds; or that they are being read, or could not be.
export type FreshListed = number | "reading" | "unread";
const MORE: Words<(title: string) => string> = {
  zh: (title) => `“${title}”的更多操作`,
  en: (title) => `More for “${title}”`,
};
const MORE_TITLE: Words = { zh: "更多操作", en: "More" };
const SETTINGS: Words = { zh: "订阅设置…", en: "Subscription settings…" };
const SEE_IN_FEEDS: Words = { zh: "在订阅空间查看", en: "View in Feeds" };
const NOT_CHECKED: Words = { zh: "没有开始检查", en: "Check not started" };
const SEE_ALL: Words = { zh: "全部标为已读", en: "Mark all as read" };
const NOT_SEEN: Words = { zh: "没有标为已读", en: "Not marked as read" };
const CHECKING_FOR_NEW: Words = { zh: "正在检查新条目…", en: "Checking for new items…" };
// The last poll, which failed when given, why, and how many times in a row it has failed; and
// when it is tried again.
const LAST_FAILED: Words<(at: ReactNode, reason: string, failures: number) => ReactNode> = {
  zh: (at, reason, failures) => (
    <>
      上次检查失败（{at}）：{reason}
      {failures > 1 && `。已连续失败 ${failures} 次`}。
    </>
  ),
  en: (at, reason, failures) => (
    <>
      Last check failed ({at}): {reason}
      {failures > 1 && `. Failed ${failures} times in a row`}.
    </>
  ),
};
const NEXT_RETRY: Words<(due: ReactNode) => ReactNode> = {
  zh: (due) => <>下次重试：{due}。</>,
  en: (due) => <> Next retry: {due}.</>,
};
const PAUSED_LINE: Words = {
  zh: "已暂停，不会自动检查。",
  en: "Paused, not checked automatically.",
};

// The list column's head for a subscription selected in the reading space: its title, linking to
// its site, and its ⋯, which checks it now or leads to its settings in the subscriptions space.
// While the subscription is read, the head names it as the list of subscriptions does.
export function SubscriptionBar({
  subscriptionId,
  title,
  site,
  checking,
  heading,
  onCheck,
}: {
  subscriptionId: string;
  title: string;
  site: string | null;
  checking: boolean;
  heading: RefObject<HTMLHeadingElement | null>;
  onCheck: () => void;
}) {
  const say = useWords();
  const { control, opening, leave } = useToggled("right");
  return (
    <div className="list-head subscription-bar">
      <h2 ref={heading} tabIndex={-1} dir="auto" title={title}>
        {site === null ? (
          title
        ) : (
          <a href={site} target="_blank" rel="noreferrer noopener">
            {title}
            <span aria-hidden="true"> ↗</span>
            <span className="heard">{say(NEW_TAB)}</span>
          </a>
        )}
      </h2>
      <button
        className="icon"
        aria-label={say(MORE)(title)}
        aria-haspopup="menu"
        title={say(MORE_TITLE)}
        {...control}
      >
        <span aria-hidden="true">⋯</span>
      </button>
      {opening !== undefined && (
        <Popup opening={opening} role="menu" label={say(MORE)(title)} onLeave={leave}>
          <MenuItem
            disabled={checking}
            onChoose={() => {
              onCheck();
              leave(true);
            }}
          >
            {say(checking ? CHECKING : CHECK_NOW)}
          </MenuItem>
          <a
            className="menu-link"
            role="menuitem"
            tabIndex={-1}
            href={subscriptionLink(subscriptionId)}
            onClick={() => leave(false)}
          >
            {say(SETTINGS)}
          </a>
        </Popup>
      )}
    </div>
  );
}

// How the subscription's checks stand, where the reader is to know it: one under way; the last
// one failed, why and when it is tried again; or it is paused, and checked only when asked. Each
// but a check under way leads to the subscription in the subscriptions space, where it is
// managed. A check that went well is not told here.
function CheckLine({ subscription, now }: { subscription: Subscription; now: Date }) {
  const say = useWords();
  const { poll } = subscription;
  if (poll.kind === "underway") {
    return <p className="poll-line">{say(CHECKING_FOR_NEW)}</p>;
  }
  const managed = (
    <a className="poll-place" href={subscriptionLink(subscription.id)}>
      {say(SEE_IN_FEEDS)}
    </a>
  );
  if (subscription.follows === "paused") {
    return (
      <p className="poll-line">
        {say(PAUSED_LINE)} {managed}
      </p>
    );
  }
  if (poll.kind === "settled") {
    return null;
  }
  const at = <Moment at={poll.at} told={toldPast(poll.at, now, say)} />;
  const due = <Moment at={poll.due} told={toldAhead(poll.due, now, say)} />;
  return (
    <p className="poll-line failed">
      {say(LAST_FAILED)(at, pageReason(poll.reason, say), poll.failures)}
      {say(NEXT_RETRY)(due)} {managed}
    </p>
  );
}

// What stands over a subscription's list in the reading space, under its head: the switch between
// the list's titles and flashes, on a row of its own, so that the subscription's name keeps the
// head's room; how its checks stand, where the reader is to know it, and why a check asked for did
// not start; how many entries it has and how many of its items are new, or, where the list holds
// its new items alone, how many those are and the press that lists all of them; and taking its new
// items for seen.
export function SubscriptionHead({
  subscription,
  now,
  checkPress,
  freshListed,
  onListAll,
  onSeenAll,
  onSeenAllFocus,
  view,
  onChooseView,
}: {
  subscription: Subscription;
  now: Date;
  // The last check asked for from the head's ⋯.
  checkPress: Press;
  // How many new items the list holds, where it holds them alone, once they are read.
  freshListed: FreshListed | undefined;
  onListAll: () => void;
  onSeenAll: (subscription: Subscription) => void;
  // The press is gone once nothing is new: where the keyboard goes then.
  onSeenAllFocus: () => void;
  view: ListView;
  onChooseView: (view: ListView) => void;
}) {
  const say = useWords();
  const seeing = usePress();

  function seeAll() {
    seeing.ask(
      () => seeSubscription(subscription.id),
      (answer) => {
        onSeenAll(answer);
        onSeenAllFocus();
      },
    );
  }

  return (
    <header className="subscription-head">
      <div className="subscription-views">
        <ListViewSwitch view={view} onChoose={onChooseView} />
      </div>
      <CheckLine subscription={subscription} now={now} />
      <Refusal press={checkPress} doing={NOT_CHECKED} />
      <div className="subscription-controls">
        <span className="subscription-counts">
          {freshListed === undefined
            ? say(ENTRIES)(subscription.postings, subscription.unseen)
            : freshListed === "reading"
              ? say(FRESH_READING)
              : freshListed === "unread"
                ? say(FRESH_UNREAD)
                : say(FRESH_LISTED)(freshListed)}
        </span>
        {freshListed !== undefined && (
          <button className="bare" onClick={onListAll}>
            {say(LIST_ALL)}
          </button>
        )}
        {subscription.unseen > 0 && (
          <button
            className="see-all"
            aria-disabled={seeing.press.state === "asking"}
            onClick={seeAll}
          >
            {say(SEE_ALL)}
          </button>
        )}
      </div>
      <Refusal press={seeing.press} doing={NOT_SEEN} />
    </header>
  );
}
