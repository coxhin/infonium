import { useEffect, useId, useState, type ReactNode, type RefObject } from "react";
import {
  changePageRule,
  pollSubscription,
  type Folder,
  type ItemEntry,
  type Subscription,
  type Way,
} from "./client";
import { CANCEL, RETRY, SAVING } from "./commonwords";
import type { Placer } from "./folders";
import { Interruption } from "./interruption";
import { addressLink, readScopeAddress } from "./links";
import { openingAt, type Opening } from "./menu";
import { PageFeed, pageReason } from "./pagefeed";
import { LayerBar, usePhoneLayers } from "./phone";
import { PlaceMenu } from "./placemenu";
import { PostingList } from "./postinglist";
import { usePress } from "./pressing";
import { Chevron, Drawing } from "./signs";
import {
  CHECKING,
  CHECK_NOW,
  FOLLOWS,
  FollowsRefusal,
  PAUSE,
  RESUME,
  Refusal,
  Unsubscribe,
  WAYS,
  WAY_NAMES,
  useFollowsChoice,
  wayOf,
} from "./subscriptioncontrols";
import { SubscribeForm, SubscribingHint, type KeptAddress } from "./subscriptions";
import { shownAddress } from "./subscriptionscope";
import { checkKey, useSubscriptionState } from "./subscriptionstate";
import { Moment, toldAhead, toldPast, useNow } from "./when";
import { useWords, type Words } from "./words";
import "./heard.css";
import "./subscriptionpanel.css";

// How many of a subscription's newest entries its panel shows: the reading space shows them all.
const PANEL_ENTRIES = 20;

const CLOSE: Words = { zh: "关闭", en: "Close" };
const NEW_TAB: Words = { zh: "（在新标签页打开网站）", en: " (opens the site in a new tab)" };
const CHECKED: Words<(at: ReactNode) => ReactNode> = {
  zh: (at) => <>{at} 检查过</>,
  en: (at) => <>Checked {at}</>,
};
const CHECKING_NOW: Words = { zh: "正在检查…", en: "Checking…" };
const FINE: Words = { zh: "正常", en: "OK" };
const PAUSED: Words = { zh: "已暂停", en: "Paused" };
const FAILED: Words = { zh: "检查失败", en: "Check failed" };
const COUNTS: Words<(entries: number, fresh: number) => string> = {
  zh: (entries, fresh) => `共 ${entries} 条，${fresh} 条新`,
  en: (entries, fresh) => `${entries === 1 ? "1 item" : `${entries} items`}, ${fresh} new`,
};
const PARTS: Words = { zh: " · ", en: " · " };
const NEXT_CHECK: Words<(due: ReactNode) => ReactNode> = {
  zh: (due) => <>下次检查：{due}。</>,
  en: (due) => <>Next check: {due}.</>,
};
const WHY_FAILED: Words<(reason: string, failures: number, due: ReactNode) => ReactNode> = {
  zh: (reason, failures, due) => (
    <>
      {reason}
      {failures > 1 && `。已连续失败 ${failures} 次`}。下次重试：{due}。
    </>
  ),
  en: (reason, failures, due) => (
    <>
      {reason}
      {failures > 1 && `. Failed ${failures} times in a row`}. Next retry: {due}.
    </>
  ),
};
const NOT_CHECKED: Words = { zh: "没有开始检查", en: "Check not started" };
const FOLDER: Words = { zh: "分类", en: "Folder" };
const UNFILED: Words = { zh: "未分类", en: "Unfiled" };
// What 分类 shows until the folders are read.
const FOLDER_UNKNOWN = "…";
const RESUMES_WITH: Words = {
  zh: "已暂停：按“继续”以后，照这里选的方式更新。",
  en: "Paused: once resumed, it updates in the way chosen here.",
};
const RECENT: Words = { zh: "最近的条目", en: "Recent items" };
const LISTED_HINT: Words = {
  zh: "只列出的，按「读取」才读进来",
  en: "An item only listed is read in when you press “Read”",
};
const LOADING: Words = { zh: "正在载入…", en: "Loading…" };
const ENTRIES_UNREAD: Words = { zh: "条目没有读到：", en: "The items could not be read: " };
const ALL_IN_READ: Words<(count: number) => string> = {
  zh: (count) => `在阅读空间看全部 ${count} 条 →`,
  en: (count) => `See all ${count === 1 ? "1 item" : `${count} items`} in Read →`,
};
const ALREADY_SUBSCRIBED: Words = {
  zh: "已经订阅过这个订阅源，这里就是它；这次没有再读取条目。",
  en: "You are already subscribed to this feed, and here it is; no items were read this time.",
};
const SUBSCRIBE: Words = { zh: "订阅", en: "Subscribe" };

// The panel's close press, which Escape presses too; on the phone, where the panel is a layer of
// the subscriptions tab, the bar with ‹ at its head takes its place.
function Close({ onClose }: { onClose: () => void }) {
  const say = useWords();
  if (usePhoneLayers() !== undefined) {
    return null;
  }
  return (
    <button className="icon panel-close" aria-label={say(CLOSE)} title={say(CLOSE)} onClick={onClose}>
      <Drawing>
        <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />
      </Drawing>
    </button>
  );
}

// How the subscription's checks stand: when the last was and how it went, or that one is under
// way, with how many entries it has and how many of its items are new; under that when the next
// is due, or why the last failed and when it is tried again.
function CheckStatus({ subscription, now }: { subscription: Subscription; now: Date }) {
  const say = useWords();
  const { poll, follows } = subscription;
  const counts = say(COUNTS)(subscription.postings, subscription.unseen);
  if (poll.kind === "underway") {
    return (
      <p className="panel-status">
        {say(CHECKING_NOW)}
        {say(PARTS)}
        {counts}
      </p>
    );
  }
  const at = <Moment at={poll.at} told={toldPast(poll.at, now, say)} />;
  const due = <Moment at={poll.due} told={toldAhead(poll.due, now, say)} />;
  const paused = follows === "paused";
  const failed = poll.kind === "failed";
  return (
    <>
      <p className="panel-status">
        {say(CHECKED)(at)}
        {say(PARTS)}
        <span className={paused ? "standing" : failed ? "standing failed" : "standing fine"}>
          {say(paused ? PAUSED : failed ? FAILED : FINE)}
        </span>
        {say(PARTS)}
        {counts}
      </p>
      {poll.kind === "failed" ? (
        <p className="panel-poll failed">{say(WHY_FAILED)(pageReason(poll.reason, say), poll.failures, due)}</p>
      ) : (
        !paused && <p className="panel-poll">{say(NEXT_CHECK)(due)}</p>
      )}
    </>
  );
}

// Saving an edited rule checks it once more. Keep the old list visible until
// the server has accepted the replacement, including when that check fails.
function PageSettings({
  subscription,
  onSaved,
}: {
  subscription: Subscription;
  onSaved: (saved: Subscription) => void;
}) {
  const say = useWords();
  const [editing, setEditing] = useState(false);
  const { press, ask } = usePress();
  if (!subscription.page) return null;
  const saving = press.state === "asking";
  return (
    <>
      <div className="panel-setting">
        <span className="setting-name">{say({ zh: "网页订阅", en: "Page feed" })}</span>
        <button
          type="button"
          aria-expanded={editing}
          disabled={saving}
          onClick={() => setEditing(!editing)}
        >
          {editing ? say(CANCEL) : say({ zh: "调整文章列表", en: "Edit article list" })}
        </button>
      </div>
      {editing && (
        <>
          <PageFeed
            address={subscription.address}
            initial={subscription.page}
            busy={saving}
            actions={(_, rule) => (
              <>
                <p className="setting-hint">
                  {say({
                    zh: "保留原有条目。这次新找到的文章只列出，以后按更新方式处理。",
                    en: "Existing items stay. New matches are only listed this time. Future checks use your update preference.",
                  })}
                </p>
                <div className="page-buttons">
                  <button
                    type="button"
                    className="primary"
                    disabled={saving || subscription.poll.kind === "underway"}
                    onClick={() => ask(
                      () => changePageRule(subscription.id, rule),
                      (saved) => {
                        setEditing(false);
                        onSaved(saved);
                      },
                    )}
                  >
                    {saving ? say(SAVING) : say({ zh: "保存规则", en: "Save rule" })}
                  </button>
                </div>
              </>
            )}
          />
          {press.state === "refused" && (
            <p className="status failed" role="alert">{pageReason(press.reason, say)}</p>
          )}
        </>
      )}
    </>
  );
}

// A word said of the subscription opened as the answer to subscribing to a feed subscribed to
// already, until the reader does something else.
function useToldAgain(again: boolean): boolean {
  const [told, setTold] = useState(again);
  useEffect(() => {
    if (!told) {
      return undefined;
    }
    const doneWith = () => setTold(false);
    document.addEventListener("pointerdown", doneWith);
    document.addEventListener("keydown", doneWith);
    return () => {
      document.removeEventListener("pointerdown", doneWith);
      document.removeEventListener("keydown", doneWith);
    };
  }, [told]);
  return told;
}

// The subscription panel, beside the table: what the subscription is and how its checks stand,
// with 立即检查, 暂停 or 继续 and 取消订阅; how it follows its feed, or while it is paused the way
// it resumes with, and the folder it is in; and its newest entries as its feed lists them, an entry read into the library
// leading to its item in the reading space, under this subscription there, and at the foot the
// way to all of them there. Its entries are read as it opens; again closely while something on
// them is under way, and otherwise each minute or just after the next check; and not at all while
// the space is out of sight, so that showing the space again asks nothing at once. The
// subscription as the panel reads it is told to the list of subscriptions, and the list's reading
// of it to the panel. A subscription removed elsewhere is told as gone.
export function SubscriptionPanel({
  subscriptionId,
  listed,
  folders,
  placer,
  seen,
  resting,
  again,
  unplaced,
  heading,
  onAnswer,
  onRead,
  onGone,
  onClose,
  onOpenItem,
  onChanged,
}: {
  subscriptionId: string;
  // The subscription as the list of subscriptions holds it, once that is read.
  listed: Subscription | undefined;
  // The folders, once they are read.
  folders: Folder[] | undefined;
  placer: Placer;
  seen: ReadonlySet<string>;
  // Whether the space is out of sight.
  resting: boolean;
  // Whether it was opened as the answer to subscribing to a feed subscribed to already.
  again: boolean;
  // Why the subscription just made was not put in the folder selected, where it was not.
  unplaced: string | undefined;
  heading: RefObject<HTMLHeadingElement | null>;
  // The subscription as the service answered a press on it.
  onAnswer: (subscription: Subscription) => void;
  // The subscription as the panel read it.
  onRead: (subscription: Subscription) => void;
  onGone: () => void;
  onClose: () => void;
  // An item the panel opens in the reading space, under this subscription.
  onOpenItem: (subscriptionId: string, itemId: string) => void;
  // What the library holds has changed by a press here.
  onChanged: () => void;
}) {
  const say = useWords();
  const now = useNow();
  const state = useSubscriptionState(subscriptionId, undefined, resting);
  const polling = usePress();
  const toldAgain = useToldAgain(again);
  const [moving, setMoving] = useState<Opening>();
  const titleId = useId();
  const followsId = useId();
  const folderLabelId = useId();
  const folderButtonId = useId();
  const entriesId = useId();
  const read = state.loaded.state === "ready" ? state.loaded.value : undefined;
  const present = read?.kind === "present" ? read : undefined;
  const subscription = listed ?? present?.subscription;

  function answered(answer: Subscription) {
    onAnswer(answer);
    state.answerSubscription(answer);
  }

  const choice = useFollowsChoice(subscriptionId, answered);

  useEffect(() => {
    if (present !== undefined) {
      onRead(present.subscription);
    }
  }, [present?.subscription]);

  useEffect(() => {
    if (read?.kind === "gone") {
      onGone();
    }
  }, [read?.kind]);

  // The entries are read again where the list sees a check the panel has not read; an item seen
  // meanwhile loses its mark by the items told as seen, and the counts are the list's.
  const listedCheck = checkKey(listed);
  useEffect(() => {
    if (
      listed !== undefined &&
      present !== undefined &&
      listedCheck !== checkKey(present.subscription)
    ) {
      state.readNow();
    }
  }, [listedCheck]);

  if (subscription === undefined) {
    return (
      <section className="subscription-panel" aria-label={say(LOADING)}>
        <LayerBar to="list" />
        <div className="panel-head">
          <Close onClose={onClose} />
        </div>
        {state.loaded.state === "failed" ? (
          <p className="status failed">
            {say(ENTRIES_UNREAD)}
            {state.loaded.reason}
            <button onClick={state.readNow}>{say(RETRY)}</button>
          </p>
        ) : (
          <p className="status">{say(LOADING)}</p>
        )}
      </section>
    );
  }

  const paused = choice.wanted.paused ?? subscription.follows === "paused";
  const way: Way | null = choice.wanted.way ?? wayOf(subscription);
  const checking = subscription.poll.kind === "underway" || polling.press.state === "asking";
  // The folder it is in, none (null) where that is none the page knows, and not known (undefined)
  // until the folders are read.
  const knownFolder =
    folders === undefined
      ? undefined
      : subscription.folder !== null && folders.some((folder) => folder.id === subscription.folder)
        ? subscription.folder
        : null;
  const folderName = folders?.find((folder) => folder.id === knownFolder)?.name;
  const postings = present?.postings.slice(0, PANEL_ENTRIES) ?? [];
  const listedOnly = postings.some(({ admission }) => admission.kind === "unadmitted");

  function check() {
    if (!checking) {
      polling.ask(() => pollSubscription(subscriptionId), answered);
    }
  }

  return (
    <section className="subscription-panel" aria-labelledby={titleId}>
      <LayerBar to="list" />
      <div className="panel-head">
        <h2 ref={heading} id={titleId} tabIndex={-1} dir="auto">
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
        <Close onClose={onClose} />
        <p className="panel-address">{shownAddress(subscription.address)}</p>
        <CheckStatus subscription={subscription} now={now} />
        {/* Stays in the page while it says nothing, so that what it comes to say is read out. */}
        <p className="status told-again" role="status">
          {toldAgain && say(ALREADY_SUBSCRIBED)}
        </p>
        {unplaced !== undefined && (
          <p className="status failed" role="alert">
            {unplaced}
          </p>
        )}
        <div className="panel-controls">
          <button aria-disabled={checking} onClick={check}>
            {say(checking ? CHECKING : CHECK_NOW)}
          </button>
          <button onClick={() => choice.pause(!paused)}>{say(paused ? RESUME : PAUSE)}</button>
          <Unsubscribe subscription={subscription} onRemoved={onGone} />
        </div>
        <Refusal press={polling.press} doing={NOT_CHECKED} />
      </div>
      <div className="panel-settings">
        <div className="panel-setting">
          <span className="setting-name" id={followsId}>
            {say(FOLLOWS)}
          </span>
          <div className="seg" role="group" aria-labelledby={followsId}>
            {WAYS.map((each) => (
              <button
                key={each}
                aria-pressed={each === way}
                onClick={() => choice.chooseWay(each)}
              >
                {say(WAY_NAMES[each])}
              </button>
            ))}
          </div>
        </div>
        {paused && <p className="setting-hint">{say(RESUMES_WITH)}</p>}
        <FollowsRefusal choice={choice} />
        <div className="panel-setting">
          <span className="setting-name" id={folderLabelId}>
            {say(FOLDER)}
          </span>
          <button
            id={folderButtonId}
            className="folder-choice"
            aria-haspopup="menu"
            aria-expanded={moving !== undefined}
            aria-labelledby={`${folderLabelId} ${folderButtonId}`}
            onClick={(event) => setMoving(openingAt(event.currentTarget))}
          >
            <span dir="auto">
              {knownFolder === undefined ? FOLDER_UNKNOWN : (folderName ?? say(UNFILED))}
            </span>
            <Chevron />
          </button>
        </div>
        <PageSettings
          key={subscription.id}
          subscription={subscription}
          onSaved={(saved) => {
            answered(saved);
            state.readNow();
            onChanged();
          }}
        />
      </div>
      <section className="panel-entries" aria-labelledby={entriesId}>
        <div className="entries-head">
          <h3 id={entriesId}>{say(RECENT)}</h3>
          {listedOnly && <span className="entries-hint">{say(LISTED_HINT)}</span>}
        </div>
        {state.interrupted && <Interruption refusal={state.refusal} />}
        {state.loaded.state === "loading" && <p className="status">{say(LOADING)}</p>}
        {state.loaded.state === "failed" && (
          <p className="status failed">
            {say(ENTRIES_UNREAD)}
            {state.loaded.reason}
            <button onClick={state.readNow}>{say(RETRY)}</button>
          </p>
        )}
        {present !== undefined && (
          <PostingList
            subscription={subscription}
            postings={postings}
            selected={undefined}
            seen={seen}
            onPosting={(posting) => {
              state.answerPosting(posting);
              onChanged();
            }}
            onOpen={(item: ItemEntry) => onOpenItem(subscriptionId, item.id)}
          />
        )}
        <a
          className="panel-foot"
          href={addressLink(readScopeAddress({ kind: "subscription", subscriptionId }))}
        >
          {say(ALL_IN_READ)(subscription.postings)}
        </a>
      </section>
      {moving !== undefined && (
        <PlaceMenu
          opening={moving}
          what={subscription.title}
          folders={placer.folders}
          current={knownFolder}
          onPlace={(folderId) =>
            placer.place({ folder: folderId, subscriptions: [subscriptionId], items: [] })
          }
          onMake={placer.make}
          onLeave={(refocus) => {
            setMoving(undefined);
            if (refocus) {
              moving.opener.focus({ preventScroll: true });
            }
          }}
        />
      )}
    </section>
  );
}

// The form that subscribes, in the panel's place: an address, kept by the space while the form is
// closed, and how many of its newest entries are read at once. What it made is handed on.
export function AddingPanel({
  heading,
  none,
  kept,
  onSubscribed,
  onClose,
}: {
  heading: RefObject<HTMLHeadingElement | null>;
  // Whether there are no subscriptions yet.
  none: boolean;
  kept: KeptAddress;
  onSubscribed: (subscription: Subscription) => void;
  onClose: () => void;
}) {
  const say = useWords();
  const titleId = useId();
  return (
    <section className="subscription-panel" aria-labelledby={titleId}>
      <LayerBar to="home" />
      <div className="panel-head">
        <h2 ref={heading} id={titleId} tabIndex={-1}>
          {say(SUBSCRIBE)}
        </h2>
        <Close onClose={onClose} />
      </div>
      <div className="panel-form">
        <SubscribeForm onSubscribed={onSubscribed} kept={kept} />
        {none && <SubscribingHint />}
      </div>
    </section>
  );
}
