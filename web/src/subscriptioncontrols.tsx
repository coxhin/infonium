import { useId, useRef, useState, useSyncExternalStore } from "react";
import { chooseFollows, requestReason, unsubscribe, type Follows, type Subscription } from "./client";
import { KEEP } from "./commonwords";
import { usePress, type Press } from "./pressing";
import { useWords, type Words } from "./words";

// What the subscriptions space does to a subscription, one or several at once: how it follows
// its feed, pausing and taking it up again, checking it now, and removing it.

// The ways a subscription follows its feed while it is not paused.
export type Way = Exclude<Follows, "paused">;
export const WAYS: readonly Way[] = ["reads", "lists"];

export const WAY_NAMES: Record<Way, Words> = {
  reads: { zh: "自动读取新条目", en: "Read new items automatically" },
  lists: { zh: "只列出新条目", en: "Only list new items" },
};
export const FOLLOWS_NAMES: Record<Follows, Words> = {
  ...WAY_NAMES,
  paused: { zh: "暂停", en: "Paused" },
};
export const FOLLOWS: Words = { zh: "更新方式", en: "Updates" };
export const PAUSE: Words = { zh: "暂停", en: "Pause" };
export const RESUME: Words = { zh: "继续", en: "Resume" };
export const CHECK_NOW: Words = { zh: "立即检查", en: "Check now" };
export const CHECKING: Words = { zh: "正在检查…", en: "Checking…" };
export const UNSUBSCRIBE: Words = { zh: "取消订阅", en: "Unsubscribe" };
export const UNSUBSCRIBING: Words = { zh: "正在取消…", en: "Unsubscribing…" };
// What goes with a subscription removed, and what stays.
export const WHAT_GOES: Words = {
  zh: "之后不再检查它，它的条目列表也会删去；已经读取的文章仍留在文库里。",
  en: "It will no longer be checked, and its list of items will be deleted; the items already read stay in the library.",
};
const UNSUBSCRIBE_ASKED: Words<(title: string) => string> = {
  zh: (title) => `取消订阅“${title}”？`,
  en: (title) => `Unsubscribe from “${title}”? `,
};
const NOT_UNSUBSCRIBED: Words = { zh: "没有取消订阅", en: "Not unsubscribed" };
const FOLLOWS_UNCHANGED: Words = { zh: "没有改变更新方式：", en: "Updates not changed: " };
// What was not done, and why.
const REFUSED: Words<(doing: string, reason: string) => string> = {
  zh: (doing, reason) => `${doing}：${reason}`,
  en: (doing, reason) => `${doing}: ${reason}`,
};

// The way each subscription followed its feed before it was paused, as this page knows it, which
// 继续 takes up again. The service keeps only that a subscription is paused: one paused before the
// page opened is taken up again reading what is new, as a new subscription reads it. A way chosen
// while a subscription is paused is kept here too, for 继续 to take up.
const waysBeforePause = new Map<string, Way>();
const listeners = new Set<() => void>();
const DEFAULT_WAY: Way = "reads";

function onWays(notify: () => void): () => void {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

export function resumingWay(subscriptionId: string): Way {
  return waysBeforePause.get(subscriptionId) ?? DEFAULT_WAY;
}

export function keepWay(subscriptionId: string, way: Way): void {
  if (waysBeforePause.get(subscriptionId) !== way) {
    waysBeforePause.set(subscriptionId, way);
    listeners.forEach((notify) => notify());
  }
}

export function useResumingWay(subscriptionId: string): Way {
  return useSyncExternalStore(onWays, () => resumingWay(subscriptionId));
}

// Pauses a subscription, keeping the way it followed its feed for 继续, or takes it up again in
// the way kept.
export function pausedOrResumed(subscription: Subscription, pause: boolean): Promise<Subscription> {
  if (pause && subscription.follows !== "paused") {
    keepWay(subscription.id, subscription.follows);
  }
  return chooseFollows(subscription.id, pause ? "paused" : resumingWay(subscription.id));
}

export function Refusal({ press, doing }: { press: Press; doing: Words }) {
  const say = useWords();
  return press.state === "refused" ? (
    <p className="status failed" role="alert">
      {say(REFUSED)(say(doing), press.reason)}
    </p>
  ) : null;
}

export type FollowsChoice = {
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
export function useFollowsChoice(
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

export function FollowsRefusal({ choice }: { choice: FollowsChoice }) {
  const say = useWords();
  return choice.refusal === undefined ? null : (
    <p className="status failed" role="alert">
      {say(FOLLOWS_UNCHANGED)}
      {choice.refusal}
    </p>
  );
}

// Removing a subscription is asked once more, saying what goes and what stays.
export function Unsubscribe({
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
      <button ref={offer} className="danger" onClick={() => setAsking(true)}>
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
