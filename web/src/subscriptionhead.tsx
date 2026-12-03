import { useId, useRef, useState, type ReactNode } from "react";
import {
  chooseFollows,
  pollSubscription,
  requestReason,
  seeSubscription,
  unsubscribe,
  type Follows,
  type Subscription,
} from "./client";
import { usePress, type Press } from "./pressing";
import { Moment, toldAhead, toldPast } from "./when";
import { useWords, type Words } from "./words";
import "./heard.css";

const FOLLOWS_NAMES: Record<Follows, Words> = {
  reads: { zh: "自动读取新条目", en: "Read new items automatically" },
  lists: { zh: "只列出新条目", en: "Only list new items" },
  paused: { zh: "暂停", en: "Paused" },
};
const FOLLOWS: Words = { zh: "更新方式", en: "Updates" };
const FOLLOWS_UNCHANGED: Words = { zh: "没有改变更新方式：", en: "Updates not changed: " };
const UNSUBSCRIBE: Words = { zh: "取消订阅", en: "Unsubscribe" };
const UNSUBSCRIBING: Words = { zh: "正在取消…", en: "Unsubscribing…" };
const KEEP: Words = { zh: "保留", en: "Keep" };
const UNSUBSCRIBE_ASKED: Words<(title: string) => string> = {
  zh: (title) => `取消订阅“${title}”？`,
  en: (title) => `Unsubscribe from “${title}”? `,
};
const WHAT_GOES: Words = {
  zh: "之后不再检查它，它的条目列表也会删去；已经读取的文章仍留在文库里。",
  en: "It will no longer be checked, and its list of items will be deleted; the items already read stay in the library.",
};
const NOT_UNSUBSCRIBED: Words = { zh: "没有取消订阅", en: "Not unsubscribed" };
const NEW_TAB: Words = { zh: "（在新标签页打开网站）", en: " (opens the site in a new tab)" };
const CHECKING: Words = { zh: "正在检查…", en: "Checking…" };
const CHECK_NOW: Words = { zh: "立即检查", en: "Check now" };
const NOT_CHECKED: Words = { zh: "没有开始检查", en: "Check not started" };
const SEE_ALL: Words = { zh: "全部标为已读", en: "Mark all as read" };
const NOT_SEEN: Words = { zh: "没有标为已读", en: "Not marked as read" };
// What was not done, and why.
const REFUSED: Words<(doing: string, reason: string) => string> = {
  zh: (doing, reason) => `${doing}：${reason}`,
  en: (doing, reason) => `${doing}: ${reason}`,
};
const CHECKING_FOR_NEW: Words = { zh: "正在检查新条目…", en: "Checking for new items…" };
// What a poll found, by the count of new postings.
const FOUND: Words<(found: number) => string> = {
  zh: (found) => (found === 0 ? "没有新条目" : `发现 ${found} 条新条目`),
  en: (found) =>
    found === 0 ? "no new items" : found === 1 ? "1 new item found" : `${found} new items found`,
};
// The last poll, made when given, and what it found.
const LAST_SETTLED: Words<(at: ReactNode, found: string) => ReactNode> = {
  zh: (at, found) => (
    <>
      上次检查：{at}，{found}。
    </>
  ),
  en: (at, found) => (
    <>
      Last check: {at}, {found}.
    </>
  ),
};
// The last poll, which failed when given, why, and how many times in a row it has failed.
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
const PAUSED_LINE: Words<(last: ReactNode) => ReactNode> = {
  zh: (last) => <>已暂停，不会自动检查。{last}</>,
  en: (last) => <>Paused, not checked automatically. {last}</>,
};
const NEXT_CHECK: Words<(last: ReactNode, due: ReactNode) => ReactNode> = {
  zh: (last, due) => (
    <>
      {last}下次检查：{due}。
    </>
  ),
  en: (last, due) => (
    <>
      {last} Next check: {due}.
    </>
  ),
};
const NEXT_RETRY: Words<(last: ReactNode, due: ReactNode) => ReactNode> = {
  zh: (last, due) => (
    <>
      {last}下次重试：{due}。
    </>
  ),
  en: (last, due) => (
    <>
      {last} Next retry: {due}.
    </>
  ),
};

function Refusal({ press, doing }: { press: Press; doing: Words }) {
  const say = useWords();
  return press.state === "refused" ? (
    <p className="status failed" role="alert">
      {say(REFUSED)(say(doing), press.reason)}
    </p>
  ) : null;
}

// One line on the latest poll: that one is under way; when the last one was, what it found or
// why it failed, and when the next is due; or that the subscription is paused, and so polled
// only when the reader asks.
function PollLine({ subscription, now }: { subscription: Subscription; now: Date }) {
  const say = useWords();
  const { poll, follows } = subscription;
  if (poll.kind === "underway") {
    return <p className="poll-line">{say(CHECKING_FOR_NEW)}</p>;
  }
  const at = <Moment at={poll.at} told={toldPast(poll.at, now, say)} />;
  const due = <Moment at={poll.due} told={toldAhead(poll.due, now, say)} />;
  const last =
    poll.kind === "settled"
      ? say(LAST_SETTLED)(at, say(FOUND)(poll.found))
      : say(LAST_FAILED)(at, poll.reason, poll.failures);
  if (follows === "paused") {
    return <p className="poll-line">{say(PAUSED_LINE)(last)}</p>;
  }
  return poll.kind === "settled" ? (
    <p className="poll-line">{say(NEXT_CHECK)(last, due)}</p>
  ) : (
    <p className="poll-line failed">{say(NEXT_RETRY)(last, due)}</p>
  );
}

// Removing a subscription is asked once more, saying what goes and what stays.
function Unsubscribe({
  subscription,
  onRemoved,
}: {
  subscription: Subscription;
  onRemoved: () => void;
}) {
  const say = useWords();
  const [asking, setAsking] = useState(false);
  const { press, ask } = usePress();
  const offer = useRef<HTMLButtonElement>(null);
  const askId = useId();

  function cancel() {
    setAsking(false);
    // The offer is drawn again after the question is gone, so it is focused once it is there.
    requestAnimationFrame(() => offer.current?.focus());
  }

  if (!asking) {
    return (
      <button ref={offer} className="quiet" onClick={() => setAsking(true)}>
        {say(UNSUBSCRIBE)}
      </button>
    );
  }
  return (
    <div
      className="confirm"
      role="group"
      aria-labelledby={askId}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          cancel();
        }
      }}
    >
      <p id={askId}>{say(UNSUBSCRIBE_ASKED)(subscription.title) + say(WHAT_GOES)}</p>
      <span className="confirm-choices">
        <button
          className="danger"
          aria-disabled={press.state === "asking"}
          onClick={() => ask(() => unsubscribe(subscription.id), onRemoved)}
        >
          {say(press.state === "asking" ? UNSUBSCRIBING : UNSUBSCRIBE)}
        </button>
        <button className="quiet" autoFocus onClick={cancel}>
          {say(KEEP)}
        </button>
      </span>
      <Refusal press={press} doing={NOT_UNSUBSCRIBED} />
    </div>
  );
}

type FollowsChoice = {
  // The choice the reader made last, while the service does not hold it yet.
  wanted: Follows | undefined;
  // Why the service refused the last choice it was sent.
  refusal: string | undefined;
  choose: (follows: Follows) => void;
};

// How the subscription follows its feed, as the reader chooses it. One choice is sent at a time,
// and a choice made meanwhile, the last of them, is sent once the one before is answered, so that
// however fast the choices come the service ends up holding the last one, which is on show until
// it does. Each answer is put on show as it comes.
function useFollowsChoice(
  subscriptionId: string,
  onAnswer: (subscription: Subscription) => void,
): FollowsChoice {
  const [wanted, setWanted] = useState<Follows>();
  const [refusal, setRefusal] = useState<string>();
  const sending = useRef(false);
  const latest = useRef<Follows>(undefined);

  function send(follows: Follows) {
    sending.current = true;
    chooseFollows(subscriptionId, follows).then(
      (answer) => {
        onAnswer(answer);
        answered(follows, undefined);
      },
      (error: unknown) => answered(follows, requestReason(error)),
    );
  }

  function answered(sent: Follows, reason: string | undefined) {
    sending.current = false;
    setRefusal(reason);
    const later = latest.current;
    if (later !== undefined && later !== sent) {
      send(later);
      return;
    }
    latest.current = undefined;
    setWanted(undefined);
  }

  function choose(follows: Follows) {
    latest.current = follows;
    setWanted(follows);
    setRefusal(undefined);
    if (!sending.current) {
      send(follows);
    }
  }

  return { wanted, refusal, choose };
}

// The head of an open subscription: its title, linking to its site; how its latest poll stands;
// a poll now; how it follows its feed; taking its new items for seen; and removing it.
export function SubscriptionHead({
  subscription,
  now,
  onAnswer,
  onSeenAll,
  onRemoved,
}: {
  subscription: Subscription;
  now: Date;
  // The subscription as the service answered a press on it.
  onAnswer: (subscription: Subscription) => void;
  onSeenAll: (subscription: Subscription) => void;
  onRemoved: () => void;
}) {
  const say = useWords();
  const polling = usePress();
  const seeing = usePress();
  const choice = useFollowsChoice(subscription.id, onAnswer);
  const followsId = useId();
  const check = useRef<HTMLButtonElement>(null);
  const underway = subscription.poll.kind === "underway" || polling.press.state === "asking";

  // The press is gone once nothing is new, so the keyboard is given to the press beside it.
  function seeAll() {
    seeing.ask(
      () => seeSubscription(subscription.id),
      (answer) => {
        onSeenAll(answer);
        check.current?.focus({ preventScroll: true });
      },
    );
  }

  return (
    <header className="subscription-head">
      <h2 title={subscription.title}>
        {subscription.site === null ? (
          subscription.title
        ) : (
          <a href={subscription.site} target="_blank" rel="noreferrer noopener">
            {subscription.title}
            <span aria-hidden="true"> ↗</span>
            <span className="heard">{say(NEW_TAB)}</span>
          </a>
        )}
      </h2>
      <PollLine subscription={subscription} now={now} />
      <div className="subscription-controls">
        <button
          ref={check}
          aria-disabled={underway}
          onClick={() =>
            !underway && polling.ask(() => pollSubscription(subscription.id), onAnswer)
          }
        >
          {say(underway ? CHECKING : CHECK_NOW)}
        </button>
        {subscription.unseen > 0 && (
          <button aria-disabled={seeing.press.state === "asking"} onClick={seeAll}>
            {say(SEE_ALL)}
          </button>
        )}
      </div>
      <Refusal press={polling.press} doing={NOT_CHECKED} />
      <Refusal press={seeing.press} doing={NOT_SEEN} />
      <div className="subscription-controls">
        <label className="follows" htmlFor={followsId}>
          {say(FOLLOWS)}
        </label>
        <select
          id={followsId}
          value={choice.wanted ?? subscription.follows}
          onChange={(event) => choice.choose(event.target.value as Follows)}
        >
          {(Object.keys(FOLLOWS_NAMES) as Follows[]).map((follows) => (
            <option key={follows} value={follows}>
              {say(FOLLOWS_NAMES[follows])}
            </option>
          ))}
        </select>
      </div>
      {choice.refusal !== undefined && (
        <p className="status failed" role="alert">
          {say(FOLLOWS_UNCHANGED)}
          {choice.refusal}
        </p>
      )}
      <Unsubscribe subscription={subscription} onRemoved={onRemoved} />
    </header>
  );
}
