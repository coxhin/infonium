import { useId, useRef, useState } from "react";
import {
  chooseWay,
  pauseSubscription,
  requestReason,
  unsubscribe,
  type Follows,
  type Subscription,
  type Way,
} from "./client";
import { KEEP } from "./commonwords";
import { RisenQuestion, useClosedOutOfSight } from "./menu";
import { usePress, type Press } from "./pressing";
import { useOneColumn } from "./windowwidth";
import { useWords, type Words } from "./words";

// What the subscriptions space does to a subscription, one or several at once: how it follows
// its feed, pausing and taking it up again, checking it now, and removing it.

// The ways a subscription follows its feed while it is not paused, one of which a paused one
// resumes with.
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

// The way the subscription follows its feed, or, while it is paused, the way the service says it
// resumes with; none where the service gives none, so that no way is pressed on a guess.
export function wayOf(subscription: Subscription): Way | null {
  return subscription.follows === "paused" ? subscription.resumes : subscription.follows;
}

export function Refusal({ press, doing }: { press: Press; doing: Words }) {
  const say = useWords();
  return press.state === "refused" ? (
    <p className="status failed" role="alert">
      {say(REFUSED)(say(doing), press.reason)}
    </p>
  ) : null;
}

// What the reader asked of how the subscription follows its feed, while the service does not
// hold it yet: that it be paused or resumed, and the way it follows its feed, or resumes with
// while it is paused.
export type Wanted = { paused?: boolean; way?: Way };

export type FollowsChoice = {
  wanted: Wanted;
  // Why the service refused the last press it was sent.
  refusal: string | undefined;
  pause: (paused: boolean) => void;
  chooseWay: (way: Way) => void;
};

// How the subscription follows its feed, as the reader presses it: 暂停 or 继续, and a way, which
// while it is paused is the way it resumes with and leaves it paused. One press is sent at a
// time. The presses made meanwhile, the last of each kind, are sent once the one before is
// answered, the way first, and a press like the last of its kind sent is not sent again: however
// fast they come, the service ends up holding what was pressed last, which is on show until it
// does, and nothing pressed of one kind undoes the other kind, as a pause made elsewhere. Each
// answer is put on show as it comes.
export function useFollowsChoice(
  subscriptionId: string,
  onAnswer: (subscription: Subscription) => void,
): FollowsChoice {
  const [wanted, setWanted] = useState<Wanted>({});
  const [refusal, setRefusal] = useState<string>();
  const sending = useRef(false);
  // The presses made while one was sent, and the last sent of each kind since the reader began
  // pressing.
  const waiting = useRef<Wanted>({});
  const sent = useRef<Wanted>({});

  function send(asked: Wanted) {
    sending.current = true;
    sent.current = { ...sent.current, ...asked };
    const request =
      asked.way !== undefined
        ? chooseWay(subscriptionId, asked.way)
        : pauseSubscription(subscriptionId, asked.paused === true);
    request.then(
      (answer) => {
        onAnswer(answer);
        answered(undefined);
      },
      (error: unknown) => answered(requestReason(error)),
    );
  }

  function answered(reason: string | undefined) {
    sending.current = false;
    setRefusal(reason);
    const { way, paused } = waiting.current;
    waiting.current = {};
    const later = [
      ...(way !== undefined && way !== sent.current.way ? [{ way }] : []),
      ...(paused !== undefined && paused !== sent.current.paused ? [{ paused }] : []),
    ];
    const [next, after] = later;
    if (next !== undefined) {
      waiting.current = after ?? {};
      send(next);
      return;
    }
    setWanted({});
  }

  function ask(asked: Wanted) {
    setWanted((before) => ({ ...before, ...asked }));
    setRefusal(undefined);
    if (sending.current) {
      waiting.current = { ...waiting.current, ...asked };
    } else {
      sent.current = {};
      send(asked);
    }
  }

  return {
    wanted,
    refusal,
    pause: (paused) => ask({ paused }),
    chooseWay: (way) => ask({ way }),
  };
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

// Removing a subscription is asked once more, saying what goes and what stays: in the offer's
// place, or in one column in an action sheet over it.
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
  const oneColumn = useOneColumn();
  useClosedOutOfSight(() => setAsking(false));

  function cancel() {
    setAsking(false);
    // The offer is drawn again after the question is gone, so it is focused once it is there.
    requestAnimationFrame(() => offer.current?.focus());
  }

  if (!asking || oneColumn) {
    return (
      <>
        <button ref={offer} className="danger" onClick={() => setAsking(true)}>
          {say(UNSUBSCRIBE)}
        </button>
        {asking && (
          <RisenQuestion
            opener={offer}
            label={say(UNSUBSCRIBE)}
            onLeave={(refocus) => (refocus ? cancel() : setAsking(false))}
          >
            <p>{say(UNSUBSCRIBE_ASKED)(subscription.title) + say(WHAT_GOES)}</p>
            <div className="choices">
              <button
                className="danger"
                aria-disabled={press.state === "asking"}
                onClick={() => ask(() => unsubscribe(subscription.id), onRemoved)}
              >
                {say(press.state === "asking" ? UNSUBSCRIBING : UNSUBSCRIBE)}
              </button>
            </div>
            <Refusal press={press} doing={NOT_UNSUBSCRIBED} />
          </RisenQuestion>
        )}
      </>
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
