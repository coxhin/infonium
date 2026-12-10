import { useId, useRef, useState } from "react";
import {
  pauseSubscription,
  pollSubscription,
  requestReason,
  unsubscribe,
  type Folder,
  type Subscription,
} from "./client";
import { KEEP, MOVE_TO_FOLDER } from "./commonwords";
import type { Placer } from "./folders";
import { openingAt, RisenQuestion, useClosedOutOfSight, type Opening } from "./menu";
import { PlaceMenu } from "./placemenu";
import {
  CHECK_NOW,
  PAUSE,
  RESUME,
  UNSUBSCRIBE,
  UNSUBSCRIBING,
  WHAT_GOES,
} from "./subscriptioncontrols";
import { isPaused } from "./subscriptionscope";
import { isGone } from "./subscriptionstate";
import { useOneColumn } from "./windowwidth";
import { ENGLISH_LIST, useWords, type Say, type Words } from "./words";
import "./subscriptionbatch.css";

const TICKED: Words<(count: number) => string> = {
  zh: (count) => `已选 ${count} 个`,
  en: (count) => `${count} selected`,
};
const BEFORE_PRESSES: Words = { zh: "：", en: ":" };
const SEVERAL: Words<(count: number) => string> = {
  zh: (count) => `${count} 个订阅`,
  en: (count) => (count === 1 ? "1 subscription" : `${count} subscriptions`),
};
const WORKING: Words = { zh: "正在处理…", en: "Working…" };
const ASKED_OF_ONE: Words<(title: string) => string> = {
  zh: (title) => `取消订阅“${title}”？`,
  en: (title) => `Unsubscribe from “${title}”? `,
};
const ASKED_OF_SEVERAL: Words<(count: number) => string> = {
  zh: (count) =>
    `取消订阅选中的 ${count} 个订阅？之后不再检查它们，它们的条目列表也会删去；已经读取的文章仍留在文库里。`,
  en: (count) =>
    `Unsubscribe from the ${count} selected subscriptions? They will no longer be checked, and their lists of items will be deleted; the items already read stay in the library.`,
};
// What a press did, by how many it did it to.
const PAUSED: Words<(count: number) => string> = {
  zh: (count) => `已暂停 ${count} 个订阅。`,
  en: (count) => (count === 1 ? "1 subscription paused." : `${count} subscriptions paused.`),
};
const RESUMED: Words<(count: number) => string> = {
  zh: (count) => `已继续 ${count} 个订阅。`,
  en: (count) => (count === 1 ? "1 subscription resumed." : `${count} subscriptions resumed.`),
};
const CHECKS_STARTED: Words<(count: number) => string> = {
  zh: (count) => `已开始检查 ${count} 个订阅。`,
  en: (count) =>
    count === 1 ? "Checking 1 subscription." : `Checking ${count} subscriptions.`,
};
const UNSUBSCRIBED: Words<(count: number) => string> = {
  zh: (count) => `已取消订阅 ${count} 个。`,
  en: (count) =>
    count === 1 ? "Unsubscribed from 1 subscription." : `Unsubscribed from ${count} subscriptions.`,
};
const MOVED: Words<(count: number, folder: string) => string> = {
  zh: (count, folder) => `已把 ${count} 个订阅移到“${folder}”。`,
  en: (count, folder) =>
    `${count === 1 ? "1 subscription" : `${count} subscriptions`} moved to “${folder}”.`,
};
const MOVED_IN: Words<(count: number) => string> = {
  zh: (count) => `已移动 ${count} 个订阅。`,
  en: (count) => (count === 1 ? "1 subscription moved." : `${count} subscriptions moved.`),
};
const MOVED_OUT: Words<(count: number) => string> = {
  zh: (count) => `已把 ${count} 个订阅移出分类。`,
  en: (count) =>
    `${count === 1 ? "1 subscription" : `${count} subscriptions`} moved out of folders.`,
};
// What a press did not do, to which, and why, and which of those stay ticked: every one of them,
// those named, or none, where all are gone.
const NOT_DONE: Words<(doing: string, which: string, still: string) => string> = {
  zh: (doing, which, still) => `${doing}：${which}。${still}`,
  en: (doing, which, still) => `${doing}: ${which}.${still === "" ? "" : ` ${still}`}`,
};
// Why a press was not done to a subscription removed meanwhile, as in another window.
const GONE: Words = { zh: "已经不在了", en: "no longer there" };
const ALL_STILL_TICKED: Words<(count: number) => string> = {
  zh: (count) => (count === 1 ? "这个订阅仍然选中。" : "这些订阅仍然选中。"),
  en: (count) => (count === 1 ? "It is still selected." : "They are still selected."),
};
const STILL_TICKED: Words<(count: number, which: string) => string> = {
  zh: (_, which) => `${which}仍然选中。`,
  en: (count, which) => `${which} ${count === 1 ? "is" : "are"} still selected.`,
};
const NOT_PAUSED: Words = { zh: "没有暂停", en: "Not paused" };
const NOT_RESUMED: Words = { zh: "没有继续", en: "Not resumed" };
const NOT_CHECKED: Words = { zh: "没有开始检查", en: "Check not started" };
const NOT_UNSUBSCRIBED: Words = { zh: "没有取消订阅", en: "Not unsubscribed" };

// What a press on several did, to be said once it is done: what it did, or what it did not do.
export type Said = { failed: boolean; text: string };

// A subscription a press was not done to, and why: infonium's reason, or that it is gone.
type Undone = { title: string; reason: string; gone: boolean };

// How many requests of one press are under way at once, at most.
const SENT_AT_ONCE = 4;

// Sends a request for each, in their order, as many at once as SENT_AT_ONCE allows, the next as one
// is answered; and what came of each, in the same order, once all are answered.
async function sentFew<Value, Answer>(
  values: readonly Value[],
  each: (value: Value) => Promise<Answer>,
): Promise<PromiseSettledResult<Answer>[]> {
  const waiting = [...values.entries()];
  const results: PromiseSettledResult<Answer>[] = [];
  async function sending(): Promise<void> {
    for (let next = waiting.shift(); next !== undefined; next = waiting.shift()) {
      const [at, value] = next;
      results[at] = await each(value).then(
        (answer): PromiseSettledResult<Answer> => ({ status: "fulfilled", value: answer }),
        (reason: unknown): PromiseSettledResult<Answer> => ({ status: "rejected", reason }),
      );
    }
  }
  await Promise.all(Array.from({ length: Math.min(SENT_AT_ONCE, values.length) }, sending));
  return results;
}

function listedSaid(which: string[], say: Say): string {
  return say({ zh: which.join("、"), en: ENGLISH_LIST.format(which) });
}

function undoneSaid(doing: Words, undone: Undone[], say: Say): Said {
  const which = undone.map(({ title, reason, gone }) => {
    const why = gone ? say(GONE) : reason;
    return say({ zh: `“${title}”（${why}）`, en: `“${title}” (${why})` });
  });
  const still = undone.filter(({ gone }) => !gone);
  const stillSaid =
    still.length === 0
      ? ""
      : still.length === undone.length
        ? say(ALL_STILL_TICKED)(still.length)
        : say(STILL_TICKED)(
            still.length,
            listedSaid(
              still.map(({ title }) => say({ zh: `“${title}”`, en: `“${title}”` })),
              say,
            ),
          );
  return { failed: true, text: say(NOT_DONE)(say(doing), listedSaid(which, say), stillSaid) };
}

// The folder all of several are in, none (null) where none of them is in one, or not one
// (undefined) where they are in different places or the folders are not read yet.
function commonFolder(
  ticked: Subscription[],
  folders: Folder[] | undefined,
): string | null | undefined {
  if (folders === undefined) {
    return undefined;
  }
  const known = new Set(folders.map((folder) => folder.id));
  const places = new Set(
    ticked.map(({ folder }) => (folder !== null && known.has(folder) ? folder : null)),
  );
  return places.size === 1 ? [...places][0] : undefined;
}

// What is done to the subscriptions ticked, above the table: how many are ticked, and 暂停, or
// 继续 where every one of them is paused, 移到分类…, 立即检查 and 取消订阅, which asks first, as
// one subscription's does, saying how many go and what goes with them. Each press is sent for
// every one of them, four at a time at most; those it was done to are unticked, and what it did is
// said, and where it failed for some, which and why, and those stay ticked; one found gone, removed
// meanwhile, is said to be no longer there, and leaves. Presses are unavailable with none ticked.
// The unsubscribe question appears in place on a wide window and in an action sheet on a phone.
export function SubscriptionBatch({
  ticked,
  folders,
  placer,
  onAnswer,
  onLeft,
  onDone,
  onSaid,
}: {
  ticked: Subscription[];
  // The folders, once they are read.
  folders: Folder[] | undefined;
  placer: Placer;
  // A subscription as the service answered a press on it.
  onAnswer: (subscription: Subscription) => void;
  // A subscription removed, or found gone.
  onLeft: (subscriptionId: string) => void;
  // The subscriptions a press was done to, which are unticked.
  onDone: (subscriptionIds: string[]) => void;
  onSaid: (said: Said | undefined) => void;
}) {
  const say = useWords();
  const [working, setWorking] = useState(false);
  const [asking, setAsking] = useState(false);
  const [moving, setMoving] = useState<Opening>();
  const offer = useRef<HTMLButtonElement>(null);
  const askId = useId();
  const oneColumn = useOneColumn();
  const resume = ticked.length > 0 && ticked.every(isPaused);
  const current = commonFolder(ticked, folders);
  const idle = working || ticked.length === 0;
  // Only the question goes: the rows stay ticked.
  useClosedOutOfSight(() => setAsking(false));

  // Sends the press for each, four at a time at most, and tells what came of it once every one is
  // answered.
  function run<Answer>(
    each: (subscription: Subscription) => Promise<Answer>,
    answered: (answer: Answer, subscription: Subscription) => void,
    done: Words<(count: number) => string>,
    doing: Words,
  ) {
    if (idle) {
      return;
    }
    const sent = ticked;
    setWorking(true);
    onSaid(undefined);
    void sentFew(sent, each).then((results) => {
      const undone: Undone[] = [];
      const did: string[] = [];
      const gone: string[] = [];
      results.forEach((result, at) => {
        const subscription = sent[at];
        if (subscription === undefined) {
          return;
        }
        if (result.status === "fulfilled") {
          answered(result.value, subscription);
          did.push(subscription.id);
        } else if (isGone(result.reason)) {
          onLeft(subscription.id);
          gone.push(subscription.id);
          undone.push({ title: subscription.title, reason: "", gone: true });
        } else {
          undone.push({
            title: subscription.title,
            reason: requestReason(result.reason),
            gone: false,
          });
        }
      });
      setWorking(false);
      setAsking(false);
      onDone([...did, ...gone]);
      onSaid(
        undone.length > 0
          ? undoneSaid(doing, undone, say)
          : { failed: false, text: say(done)(did.length) },
      );
    });
  }

  function pauseOrResume() {
    run(
      (subscription) =>
        resume || !isPaused(subscription)
          ? pauseSubscription(subscription.id, !resume)
          : Promise.resolve(subscription),
      onAnswer,
      resume ? RESUMED : PAUSED,
      resume ? NOT_RESUMED : NOT_PAUSED,
    );
  }

  function check() {
    run(
      (subscription) =>
        subscription.poll.kind === "underway"
          ? Promise.resolve(subscription)
          : pollSubscription(subscription.id),
      onAnswer,
      CHECKS_STARTED,
      NOT_CHECKED,
    );
  }

  function remove() {
    run(
      (subscription) => unsubscribe(subscription.id),
      (_, subscription) => onLeft(subscription.id),
      UNSUBSCRIBED,
      NOT_UNSUBSCRIBED,
    );
  }

  async function place(folderId: string | null) {
    const ids = ticked.map((subscription) => subscription.id);
    await placer.place({ folder: folderId, subscriptions: ids, items: [] });
    // A folder made in the menu is not among those known yet, and is not named.
    const name = folders?.find((folder) => folder.id === folderId)?.name;
    onDone(ids);
    onSaid({
      failed: false,
      text:
        folderId === null
          ? say(MOVED_OUT)(ids.length)
          : name === undefined
            ? say(MOVED_IN)(ids.length)
            : say(MOVED)(ids.length, name),
    });
  }

  function cancel() {
    setAsking(false);
    // The offer is drawn again after the question is gone, so it is focused once it is there.
    requestAnimationFrame(() => offer.current?.focus());
  }

  const [one] = ticked;
  const asked =
    ticked.length === 1 && one !== undefined
      ? say(ASKED_OF_ONE)(one.title) + say(WHAT_GOES)
      : say(ASKED_OF_SEVERAL)(ticked.length);
  if (asking && !oneColumn) {
    return (
      <div
        className="subscription-batch confirm"
        role="group"
        aria-labelledby={askId}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            cancel();
          }
        }}
      >
        <p id={askId}>{asked}</p>
        <span className="confirm-choices">
          <button className="danger" aria-disabled={working} onClick={remove}>
            {say(working ? UNSUBSCRIBING : UNSUBSCRIBE)}
          </button>
          <button className="quiet" autoFocus onClick={cancel}>
            {say(KEEP)}
          </button>
        </span>
      </div>
    );
  }
  return (
    <div className="subscription-batch" role="group" aria-label={say(TICKED)(ticked.length)}>
      <span className="batch-count" aria-hidden="true">
        {say(TICKED)(ticked.length)}
        {say(BEFORE_PRESSES)}
      </span>
      <button aria-disabled={idle} onClick={pauseOrResume}>
        {say(resume ? RESUME : PAUSE)}
      </button>
      <button
        aria-disabled={idle}
        aria-haspopup="menu"
        aria-expanded={moving !== undefined}
        onClick={(event) => !idle && setMoving(openingAt(event.currentTarget))}
      >
        {say(MOVE_TO_FOLDER)}
      </button>
      <button aria-disabled={idle} onClick={check}>
        {say(CHECK_NOW)}
      </button>
      <button
        ref={offer}
        className="danger"
        aria-disabled={idle}
        onClick={() => !idle && setAsking(true)}
      >
        {say(UNSUBSCRIBE)}
      </button>
      {working && (
        <span className="batch-working" role="status">
          {say(WORKING)}
        </span>
      )}
      {asking && (
        <RisenQuestion
          opener={offer}
          label={say(UNSUBSCRIBE)}
          onLeave={(refocus) => (refocus ? cancel() : setAsking(false))}
        >
          <p>{asked}</p>
          <div className="choices">
            <button className="danger" aria-disabled={working} onClick={remove}>
              {say(working ? UNSUBSCRIBING : UNSUBSCRIBE)}
            </button>
          </div>
        </RisenQuestion>
      )}
      {moving !== undefined && (
        <PlaceMenu
          opening={moving}
          what={say(SEVERAL)(ticked.length)}
          folders={placer.folders}
          current={current}
          onPlace={place}
          onMake={placer.make}
          onLeave={(refocus) => {
            setMoving(undefined);
            if (refocus) {
              moving.opener.focus({ preventScroll: true });
            }
          }}
        />
      )}
    </div>
  );
}
