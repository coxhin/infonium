import { useId, useState, type FormEvent } from "react";
import { Refused, requestReason, subscribe, type PageRule, type Subscription } from "./client";
import { subscriptionLink, webAddress } from "./links";
import { PageFeed, pageReason } from "./pagefeed";
import { usePress } from "./pressing";
import { useWords, type Say, type Words } from "./words";
import "./heard.css";
import "./subscriptions.css";

// How many of the newest postings a new subscription may have read at once, and how many unless
// the reader chooses otherwise.
const ADMITTED_CHOICES = [0, 1, 3, 5, 10];
export const ADMITTED_AT_FIRST = 3;

const CHECKING: Words = { zh: "检查中…", en: "Checking…" };
const PAUSED: Words = { zh: "已暂停", en: "Paused" };
const CHECK_FAILED: Words = { zh: "检查失败", en: "Check failed" };
const ADDRESS: Words = { zh: "要订阅的地址", en: "Address to subscribe to" };
const PASTE_ADDRESS: Words = { zh: "粘贴要订阅的地址", en: "Paste an address" };
const SUBSCRIBING: Words = { zh: "订阅中…", en: "Subscribing…" };
const SUBSCRIBE: Words = { zh: "订阅", en: "Subscribe" };
const TAKES: Words = {
  zh: "订阅源（RSS、Atom、JSON Feed）、播客、YouTube 频道、网站的页面，或 rsshub:// 路由",
  en: "A feed (RSS, Atom, JSON Feed), a podcast, a YouTube channel, a site's page, or an rsshub:// route",
};
// The words around the choice of how many of the newest postings are read at once, the second
// as many as the choice counts.
const ADMITTED_BEFORE: Words = { zh: "订阅后先读取最新的", en: "On subscribing, read the newest" };
const ADMITTED_AFTER: Words<(count: number) => string> = {
  zh: () => "条",
  en: (count) => (count === 1 ? "item" : "items"),
};
const FINDING: Words = {
  zh: "正在查找并读取订阅源，可能要半分钟…",
  en: "Finding and reading the feed. This may take half a minute…",
};
const WHAT_FOR: Words = {
  zh: "订阅一个博客、新闻网站、播客或 YouTube 频道后，infonium 会定时检查它，把新的文章和节目读进文库。没有订阅源的网站也可以从网页选择文章。",
  en: "Subscribe to a blog, a news site, a podcast or a YouTube channel, and infonium checks it regularly and reads its new articles and episodes into the library. For sites without feeds, you can choose articles from the page.",
};

// A word on how a subscription stands, where a reader must know it.
export function stateWord(subscription: Subscription, say: Say): string | undefined {
  if (subscription.poll.kind === "underway") {
    return say(CHECKING);
  }
  if (subscription.follows === "paused") {
    return say(PAUSED);
  }
  return subscription.poll.kind === "failed" ? say(CHECK_FAILED) : undefined;
}

// The address typed in a form that subscribes, kept where the form is drawn from, and what keeps
// another.
export type KeptAddress = [string, (address: string) => void];

// Subscribing to an address: the address, how many of the newest postings are read at once,
// and what came of it. The answer is handed on; a refusal is said under the field. The address
// typed is kept where it is given one to keep it in, while the form is closed, until a
// subscription is made from it.
export function SubscribeForm({
  onSubscribed,
  kept,
}: {
  onSubscribed: (subscription: Subscription) => void;
  kept?: KeptAddress;
}) {
  const say = useWords();
  const own = useState("");
  const [address, setAddress] = kept ?? own;
  const [admitted, setAdmitted] = useState(ADMITTED_AT_FIRST);
  const { press, ask } = usePress();
  const [page, setPage] = useState(false);
  const [missing, setMissing] = useState("");
  const [refusedAt, setRefusedAt] = useState("");
  const fieldId = useId();
  const hintId = useId();
  const asking = press.state === "asking";

  const web = webAddress(address.trim()) !== null;

  function follow(rule?: PageRule) {
    setRefusedAt(address);
    ask(
      async () => {
        try {
          return await subscribe(address, admitted, "reads", null, rule);
        } catch (error) {
          if (web && !rule && error instanceof Refused && error.status === 400) {
            setMissing(requestReason(error));
            setPage(true);
            return null;
          }
          throw error;
        }
      },
      (subscription) => {
        if (!subscription) return;
        setAddress("");
        setPage(false);
        onSubscribed(subscription);
      },
    );
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!asking && !page) follow();
  }

  return (
    <div className="subscribe-options">
      <form className="subscribe" onSubmit={submit}>
        <label className="heard" htmlFor={fieldId}>
          {say(ADDRESS)}
        </label>
        <div className="subscribe-row">
          <input
            id={fieldId}
            type="text"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            required
            autoFocus
            readOnly={asking}
            placeholder={say(PASTE_ADDRESS)}
            aria-describedby={hintId}
            value={address}
            onChange={(event) => {
              setAddress(event.target.value);
              setPage(false);
              setMissing("");
              setRefusedAt("");
            }}
          />
          {page ? (
            <button
              type="button"
              disabled={asking}
              onClick={() => {
                setPage(false);
                setMissing("");
                setRefusedAt("");
              }}
            >
              {say({ zh: "返回", en: "Back" })}
            </button>
          ) : (
            <button className="primary" aria-disabled={asking}>
              {say(asking ? SUBSCRIBING : SUBSCRIBE)}
            </button>
          )}
        </div>
        <p id={hintId} className="hint">
          {say(TAKES)}
        </p>
        <label className="admitted">
          {say(ADMITTED_BEFORE)}
          <select
            value={admitted}
            disabled={asking}
            onChange={(event) => setAdmitted(Number(event.target.value))}
          >
            {ADMITTED_CHOICES.map((count) => (
              <option key={count} value={count}>
                {count}
              </option>
            ))}
          </select>
          {say(ADMITTED_AFTER)(admitted)}
        </label>
        {/* Stays in the page while it says nothing, so that what it comes to say is read out. */}
        <p className="status" role="status">
          {asking && say(page ? SUBSCRIBING : FINDING)}
        </p>
        {web && !page && (
          <button type="button" className="quiet" disabled={asking} onClick={() => setPage(true)}>
            {say({ zh: "从网页选择文章", en: "Choose articles from the page" })}
          </button>
        )}
      </form>
      {page && missing && (
        <details className="page-missing">
          <summary>
            {say({ zh: "未找到可用的订阅源，查看原因", en: "No feed found. Show details" })}
          </summary>
          <p>{missing}</p>
        </details>
      )}
      {page && web && (
        <PageFeed
          key={address}
          address={address}
          busy={asking}
          actions={(look, rule) => look.subscribed === null ? (
            <div className="page-buttons">
              <button type="button" className="primary" disabled={asking} onClick={() => follow(rule)}>
                {say({ zh: "订阅这个网页", en: "Subscribe to this page" })}
              </button>
            </div>
          ) : (
            <a href={subscriptionLink(look.subscribed)}>
              {say({ zh: "已订阅，打开订阅", en: "Already subscribed. Open feed" })}
            </a>
          )}
        />
      )}
      {press.state === "refused" && refusedAt === address && (
        <p className="status failed" role="alert">
          {page ? pageReason(press.reason, say) : press.reason}
        </p>
      )}
    </div>
  );
}

// What subscribing is for, said where there are no subscriptions yet.
export function SubscribingHint() {
  const say = useWords();
  return <p className="status">{say(WHAT_FOR)}</p>;
}
