import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type RefObject } from "react";
import { pollSubscription, type Subscription } from "./client";
import { OPENING, RETRY } from "./commonwords";
import type { Placer } from "./folders";
import { Interruption } from "./interruption";
import { usePress } from "./pressing";
import type { ListView } from "./remembered";
import { SubscriptionBar, SubscriptionHead, type FreshListed } from "./subscriptionhead";
import { SubscriptionItems } from "./subscriptionitems";
import { checkKey, useSubscriptionState } from "./subscriptionstate";
import { useNow } from "./when";
import { useWords, type Words } from "./words";

const ALREADY_SUBSCRIBED: Words = {
  zh: "已经订阅过这个订阅源，这里就是它；这次没有再读取条目。",
  en: "You are already subscribed to this feed, and here it is; no items were read this time.",
};
const UNOPENED: Words = {
  zh: "打不开这个订阅：",
  en: "This subscription could not be opened: ",
};
const SUBSCRIPTION: Words = { zh: "订阅", en: "Subscription" };

// The list of a subscription's new items alone, where the list column shows it in place of all
// that the subscription brought: how many it holds, once they are read, and the list.
export type FreshOnly = { count: FreshListed; list: ReactNode };

// One subscription, selected in the reading space: its head, which names it and stays in place,
// what is said of it, and under that how its checks stand and what it brought, which scroll, read
// again while they are on show, and not while another space is; or its new items alone. The
// subscription as read here is told to the column, so that the sidebar's row of it and its count
// of new items say the same. What it brought is read again when an item is told as seen; one
// opened at an item looks for that item's entry and brings it into view. One opened as the answer
// to subscribing to a feed subscribed to already says so, until the reader does something else.
// Its list shows titles or flashes, as every list of the reading space does, by the switch in its
// head.
export function SubscriptionPane({
  subscriptionId,
  resting,
  sought,
  again,
  listed,
  heading,
  selected,
  seen,
  present,
  placer,
  subscriptionTitles,
  subscriptionFolders,
  listView,
  onChooseListView,
  freshOnly,
  onView,
  onGone,
  onChanged,
  onListAll,
}: {
  subscriptionId: string;
  // Whether the reading space is out of sight, where the subscription is not read.
  resting: boolean;
  sought: string | undefined;
  again: boolean;
  // The subscription as the list of subscriptions holds it, whose title names it while it is
  // read.
  listed: Subscription | undefined;
  heading: RefObject<HTMLHeadingElement | null>;
  selected: string | undefined;
  seen: ReadonlySet<string>;
  present: ReadonlySet<string>;
  placer: Placer;
  subscriptionTitles: ReadonlyMap<string, string>;
  subscriptionFolders: ReadonlyMap<string, string>;
  listView: ListView;
  onChooseListView: (view: ListView) => void;
  freshOnly: FreshOnly | undefined;
  onView: (subscription: Subscription) => void;
  onGone: (subscriptionId: string) => void;
  // What the library holds has changed by a press here.
  onChanged: () => void;
  onListAll: () => void;
}) {
  const say = useWords();
  const state = useSubscriptionState(subscriptionId, sought, resting);
  const now = useNow();
  const polling = usePress();
  const view = useRef<HTMLDivElement>(null);
  const { loaded } = state;
  const value = loaded.state === "ready" ? loaded.value : undefined;
  const subscription = value?.kind === "present" ? value.subscription : undefined;
  const checking = subscription?.poll.kind === "underway" || polling.press.state === "asking";

  useEffect(() => {
    if (subscription !== undefined) {
      onView(subscription);
    }
  }, [subscription]);

  useEffect(() => {
    if (value?.kind === "gone") {
      onGone(subscriptionId);
    }
  }, [value?.kind]);

  const [toldAgain, setToldAgain] = useState(again);
  useEffect(() => {
    if (!toldAgain) {
      return undefined;
    }
    const doneWith = () => setToldAgain(false);
    document.addEventListener("pointerdown", doneWith);
    document.addEventListener("keydown", doneWith);
    return () => {
      document.removeEventListener("pointerdown", doneWith);
      document.removeEventListener("keydown", doneWith);
    };
  }, [toldAgain]);

  // What it brought is read again where the list of subscriptions sees a check not read here, as
  // one asked for in the subscriptions space: while the reading space is out of sight, once it is
  // on show again.
  const listedCheck = checkKey(listed);
  useEffect(() => {
    if (
      listed !== undefined &&
      subscription !== undefined &&
      listedCheck !== checkKey(subscription)
    ) {
      state.readNow();
    }
  }, [listedCheck]);

  const toldSeen = useRef(seen.size);
  useEffect(() => {
    if (seen.size !== toldSeen.current) {
      toldSeen.current = seen.size;
      state.readNow();
    }
  }, [seen.size]);

  // The entry of the item sought is brought into view once it is among those read.
  const broughtIntoView = useRef(sought === undefined);
  useLayoutEffect(() => {
    if (broughtIntoView.current || value?.kind !== "present") {
      return;
    }
    broughtIntoView.current = true;
    view.current
      ?.querySelector(`[data-item="${CSS.escape(sought ?? "")}"]`)
      ?.scrollIntoView({ block: "center" });
  }, [value]);

  function check() {
    if (!checking) {
      polling.ask(() => pollSubscription(subscriptionId), state.answerSubscription);
    }
  }

  return (
    <div className="subscription-pane">
      <SubscriptionBar
        subscriptionId={subscriptionId}
        title={subscription?.title ?? listed?.title ?? say(SUBSCRIPTION)}
        site={subscription?.site ?? null}
        checking={checking}
        heading={heading}
        onCheck={check}
      />
      <div className="pane-bar">
        {state.interrupted && <Interruption refusal={state.refusal} />}
        {/* Stays in the page while it says nothing, so that what it comes to say is read out. */}
        <p className="status told-again" role="status">
          {toldAgain && say(ALREADY_SUBSCRIBED)}
        </p>
      </div>
      <div className="list-view" ref={view}>
        {loaded.state === "loading" && <p className="status">{say(OPENING)}</p>}
        {loaded.state === "failed" && (
          <p className="status failed">
            {say(UNOPENED)}
            {loaded.reason}
            <button onClick={state.readNow}>{say(RETRY)}</button>
          </p>
        )}
        {value?.kind === "present" && (
          <>
            <SubscriptionHead
              subscription={value.subscription}
              now={now}
              checkPress={polling.press}
              freshListed={freshOnly?.count}
              onListAll={onListAll}
              onSeenAll={(answer) => {
                state.answerSubscription(answer);
                onChanged();
              }}
              onSeenAllFocus={() => heading.current?.focus({ preventScroll: true })}
              view={listView}
              onChooseView={onChooseListView}
            />
            {freshOnly?.list ?? (
              <SubscriptionItems
                subscription={value.subscription}
                postings={value.postings}
                subscriptionTitles={subscriptionTitles}
                subscriptionFolders={subscriptionFolders}
                selected={selected}
                seen={seen}
                present={present}
                placer={placer}
                older={state.older}
                onOlder={state.readOlder}
                onPosting={(posting) => {
                  state.answerPosting(posting);
                  onChanged();
                }}
                view={listView}
                resting={resting}
                onFlashLineLeft={() => heading.current?.focus()}
              />
            )}
          </>
        )}
      </div>
    </div>
  );
}
