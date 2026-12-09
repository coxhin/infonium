import { useCallback, useRef, useState } from "react";
import {
  isUnanswered,
  listPostings,
  readSubscription,
  Refused,
  requestReason,
  type Posting,
  type Subscription,
} from "./client";
import { isBeingRead } from "./entry";
import { LIST_INTERVAL_MS, useWatched, type Watched } from "./loading";
import { isPollDue, untilNextPoll } from "./nextpoll";
import { useMarksHeard } from "./readingmarks";

// How many postings are read at a time: the newest when a subscription is opened, and as many
// older ones each time the reader asks for more.
export const POSTINGS_AT_A_TIME = 50;
// The most postings the service gives in one answer.
const MOST_AT_ONCE = 200;
// How many of the newest postings are looked through for the one whose item is open, when a
// subscription is opened at that item.
const SOUGHT_AMONG = 1000;
const NOT_FOUND = 404;

// Whether the service refused a request on a subscription because it is not in the library: it was
// removed, as in another window.
export function isGone(error: unknown): boolean {
  return error instanceof Refused && error.status === NOT_FOUND;
}

// The state of the subscription open in the list column: the subscription, and the postings
// read of it so far, the newest first, which run without a gap from the newest to the oldest
// read; or that it is gone, removed elsewhere.
export type SubscriptionState =
  | { kind: "present"; subscription: Subscription; postings: Posting[] }
  | { kind: "gone" };

export type OlderReading =
  | { state: "idle" }
  | { state: "reading" }
  | { state: "failed"; reason: string };
const IDLE: OlderReading = { state: "idle" };

// Whether what is listed is under way: a poll, one whose time has come, a posting that waits to
// be handed to the library, or an item being read.
function isUnsettled(state: SubscriptionState): boolean {
  return (
    state.kind === "present" &&
    (state.subscription.poll.kind === "underway" ||
      isPollDue(state.subscription, Date.now()) ||
      state.postings.some(
        ({ admission }) =>
          admission.kind === "awaited" ||
          (admission.kind === "admitted" && isBeingRead(admission.item)),
      ))
  );
}

// The postings of numbers from the floor up, the newest first, read page by page from the
// newest; each page asks for as many as are held, and a page more, so that one page does in
// most readings.
async function postingsDownTo(
  subscriptionId: string,
  floor: number,
  held: number,
): Promise<Posting[]> {
  const read: Posting[] = [];
  const limit = Math.min(MOST_AT_ONCE, held + POSTINGS_AT_A_TIME);
  let before: number | undefined;
  for (;;) {
    const page = await listPostings(subscriptionId, before, limit);
    read.push(...page.filter((posting) => posting.number >= floor));
    const last = page.at(-1);
    if (page.length < limit || last === undefined || last.number <= floor) {
      return read;
    }
    before = last.number;
  }
}

// The newest postings, read until the one whose item is sought is among them, or as many as
// are looked through have been read.
async function postingsSeeking(subscriptionId: string, sought: string): Promise<Posting[]> {
  const read: Posting[] = [];
  let before: number | undefined;
  for (;;) {
    const page = await listPostings(subscriptionId, before, MOST_AT_ONCE);
    read.push(...page);
    const last = page.at(-1);
    const found = page.some(
      ({ admission }) => admission.kind === "admitted" && admission.item.id === sought,
    );
    if (found || page.length < MOST_AT_ONCE || last === undefined || read.length >= SOUGHT_AMONG) {
      return found ? read : read.slice(0, POSTINGS_AT_A_TIME);
    }
    before = last.number;
  }
}

// Postings read again from the newest down to a floor, in place of those held from that floor
// up, above those held below it, which were read meanwhile.
function withOlder(fresh: Posting[], held: Posting[], floor: number): Posting[] {
  return [...fresh, ...held.filter((posting) => posting.number < floor)];
}

// Postings held, and below them those of a page of older ones that are older than the oldest
// held when the page was asked for.
function withPage(held: Posting[], page: Posting[], oldest: number): Posting[] {
  return [...held, ...page.filter((posting) => posting.number < oldest)];
}

function withPosting(state: SubscriptionState, posting: Posting): SubscriptionState {
  return state.kind === "present"
    ? {
        ...state,
        postings: state.postings.map((held) => (held.number === posting.number ? posting : held)),
      }
    : state;
}

// A subscription's check, and how it follows its feed, as the list of subscriptions and an open
// subscription each read them, for the open one to be read again when the list sees either change,
// as by a pause made in the subscriptions space.
export function checkKey(subscription: Subscription | undefined): string {
  if (subscription === undefined) {
    return "";
  }
  const { poll } = subscription;
  const at = poll.kind === "underway" ? "" : poll.at;
  return `${poll.kind}|${at}|${subscription.postings}|${subscription.follows}`;
}

export type SubscriptionWatch = Watched<SubscriptionState> & {
  older: OlderReading;
  readOlder: () => void;
  // What the service answered a press on the subscription, or on one of its postings, with,
  // put in what is on show when it arrives: the subscription's own fields, or the one posting.
  answerSubscription: (subscription: Subscription) => void;
  answerPosting: (posting: Posting) => void;
};

// The open subscription's state, read again every 1.5 seconds while something on it is under
// way and every minute otherwise; it is open only while it is on show, and is not read while it
// rests, out of sight in a space another is shown over, nor at once as it wakes, so that showing
// the space again asks nothing of the service at once. A reading again keeps the place the
// reader went down to: it reads every posting from the newest down to the oldest held, and puts
// them above the older ones read meanwhile. The first reading, of a subscription opened at an
// item, reads on until that item's posting is among those read. It is read again as this page
// changes an item's marks or the trash, which change what its entries say and its count of new
// items; while it rests, once it wakes.
export function useSubscriptionState(
  subscriptionId: string,
  sought: string | undefined,
  resting: boolean,
): SubscriptionWatch {
  // The postings on show, as far as this page knows them; a page of older ones is held at once,
  // before it is drawn, for a reading that arrives meanwhile to keep it.
  const held = useRef<Posting[] | undefined>(undefined);
  const load = useCallback(async (): Promise<SubscriptionState> => {
    const before = held.current;
    const floor = before?.at(-1)?.number;
    try {
      const [subscription, fresh] = await Promise.all([
        readSubscription(subscriptionId),
        before === undefined || floor === undefined
          ? sought === undefined
            ? listPostings(subscriptionId, undefined, POSTINGS_AT_A_TIME)
            : postingsSeeking(subscriptionId, sought)
          : postingsDownTo(subscriptionId, floor, before.length),
      ]);
      const postings = floor === undefined ? fresh : withOlder(fresh, held.current ?? [], floor);
      return { kind: "present", subscription, postings };
    } catch (error) {
      if (isGone(error)) {
        return { kind: "gone" };
      }
      throw error;
    }
  }, [subscriptionId, sought]);
  const watched = useWatched(load, subscriptionId, isUnsettled, {
    interval: (state) =>
      state.kind === "present" ? untilNextPoll([state.subscription], Date.now()) : LIST_INTERVAL_MS,
    unanswered: isUnanswered,
    resting,
  });
  held.current =
    watched.loaded.state === "ready" && watched.loaded.value.kind === "present"
      ? watched.loaded.value.postings
      : undefined;

  useMarksHeard((change) => {
    if (change.kind !== "seen") {
      watched.readNow();
    }
  });

  const [older, setOlder] = useState<OlderReading>(IDLE);
  const { replace, answer } = watched;
  const readOlder = useCallback(() => {
    const oldest = held.current?.at(-1);
    if (oldest === undefined) {
      return;
    }
    setOlder({ state: "reading" });
    listPostings(subscriptionId, oldest.number, POSTINGS_AT_A_TIME).then(
      (page) => {
        setOlder(IDLE);
        if (held.current !== undefined) {
          held.current = withPage(held.current, page, oldest.number);
        }
        replace((state) =>
          state.kind === "present"
            ? { ...state, postings: withPage(state.postings, page, oldest.number) }
            : state,
        );
      },
      (error: unknown) => setOlder({ state: "failed", reason: requestReason(error) }),
    );
  }, [subscriptionId, replace]);
  const answerSubscription = useCallback(
    (subscription: Subscription) =>
      answer((state) => (state.kind === "present" ? { ...state, subscription } : state)),
    [answer],
  );
  const answerPosting = useCallback(
    (posting: Posting) => answer((state) => withPosting(state, posting)),
    [answer],
  );
  return { ...watched, older, readOlder, answerSubscription, answerPosting };
}
