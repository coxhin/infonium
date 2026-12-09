import { useRef, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { readPosting, type ItemEntry, type Posting, type Subscription } from "./client";
import { PARTS_APART, RETRY } from "./commonwords";
import { isNew } from "./entry";
import { itemLink } from "./links";
import { MediaTag } from "./mediaicon";
import { NewDot, NewHeard } from "./newmarks";
import { usePress } from "./pressing";
import { ITEM_MEDIA_NAMES } from "./sidebarselection";
import { POSTINGS_AT_A_TIME, type OlderReading } from "./subscriptionstate";
import { Moment, toldDay, useNow } from "./when";
import { useWords, type Words } from "./words";
import "./heard.css";

const READ: Words = { zh: "读取", en: "Read" };
const LISTED: Words = { zh: "只列出", en: "Only listed" };
const AWAITED: Words = { zh: "等待读取", en: "Waiting to be read" };
const READING_FAILED: Words = { zh: "读取失败", en: "Reading failed" };
const WHY: Words = { zh: "：", en: ": " };
const READING: Words = { zh: "读取中…", en: "Reading…" };
// An entry whose item is in the trash, which no check reads again; and one whose item was deleted
// for good, which is read again only by 读取.
const IN_TRASH: Words = { zh: "在回收站", en: "In the trash" };
const DELETED: Words = { zh: "已永久删除", en: "Deleted for good" };
const NOT_READ: Words = { zh: "没有读取：", en: "Not read: " };
export const NO_POSTINGS: Words = { zh: "这个订阅源现在没有条目。", en: "This feed has no items now." };
export const POSTINGS: Words = { zh: "条目", en: "Items" };
const LOADING: Words = { zh: "正在载入…", en: "Loading…" };
// The press that brings older postings: as many as it brings, and how many there are left.
const OLDER: Words<(brought: number, left: number) => string> = {
  zh: (brought, left) => `载入更早的 ${brought} 条（还有 ${left} 条）`,
  en: (brought, left) =>
    `Load ${brought === 1 ? "1 older item" : `${brought} older items`} (${left} left)`,
};
const OLDER_UNREAD: Words = { zh: "没有载入更早的条目：", en: "Older items not loaded: " };

// A posting's row takes the keyboard where the row's press went away once answered; Enter there
// does what the row offers now: opens its item, or presses 读取 or 重试.
function actOnEnter(event: KeyboardEvent<HTMLLIElement>) {
  if (event.key === "Enter" && event.target === event.currentTarget) {
    event.currentTarget.querySelector<HTMLElement>("a, button")?.click();
  }
}

// Whether a press on a link opens it in the page, not in another tab or window.
export function opensHere(event: MouseEvent): boolean {
  return (
    event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
  );
}

// A posting the list shows, its title over a line of when it was published and what has come of
// it: its item, read, as a link to the reader, with its media; its item being read, or failed with
// the reason and a press to try again; its item in the trash; waiting its turn; only listed, or
// its item deleted for good, with a press that has it read now. The posting whose item is open
// in the reader is marked, whatever its reading. An item opened here in the page is told first,
// for the reading space to select what it is opened under.
export function PostingRow({
  subscriptionId,
  posting,
  selected,
  seen,
  now,
  onPosting,
  onOpen,
}: {
  subscriptionId: string;
  posting: Posting;
  selected: string | undefined;
  seen: ReadonlySet<string>;
  now: Date;
  onPosting: (posting: Posting) => void;
  onOpen?: (item: ItemEntry) => void;
}) {
  const say = useWords();
  const { press, ask } = usePress();
  const row = useRef<HTMLLIElement>(null);
  const { admission } = posting;
  const published = posting.published !== null && (
    <Moment at={posting.published} told={toldDay(posting.published, now, say)} />
  );

  if (
    admission.kind === "admitted" &&
    admission.item.reading.kind === "read" &&
    admission.item.trash === null
  ) {
    const item = admission.item;
    const fresh = isNew(item, seen);
    return (
      <li
        data-item={item.id}
        data-posting={posting.number}
        ref={row}
        tabIndex={-1}
        onKeyDown={actOnEnter}
      >
        <a
          href={itemLink(item.id)}
          className={fresh ? "posting new" : "posting"}
          aria-current={item.id === selected}
          title={posting.title}
          onClick={(event) => opensHere(event) && onOpen?.(item)}
        >
          <span className="posting-title">
            {fresh && <NewDot />}
            {posting.title}
            {fresh && <NewHeard />}
          </span>
          <small>
            {published}
            {item.media !== null && (
              <>
                <MediaTag media={item.media} />
                <span className="heard">
                  {say(PARTS_APART)}
                  {say(ITEM_MEDIA_NAMES[item.media])}
                </span>
              </>
            )}
          </small>
        </a>
      </li>
    );
  }

  // The press is gone once the posting is admitted, so the keyboard is kept on its row.
  function readNow() {
    ask(
      () => readPosting(subscriptionId, posting.number),
      (answer) => {
        onPosting(answer);
        row.current?.focus({ preventScroll: true });
      },
    );
  }

  let state: ReactNode;
  let action: ReactNode;
  switch (admission.kind) {
    case "unadmitted":
      state = say(LISTED);
      action = (
        <button aria-disabled={press.state === "asking"} onClick={readNow}>
          {say(READ)}
        </button>
      );
      break;
    case "awaited":
      state = say(AWAITED);
      break;
    case "deleted":
      state = say(DELETED);
      action = (
        <button aria-disabled={press.state === "asking"} onClick={readNow}>
          {say(READ)}
        </button>
      );
      break;
    case "admitted":
      if (admission.item.trash !== null) {
        state = say(IN_TRASH);
      } else if (admission.item.reading.attempt.kind === "failed") {
        const { reason } = admission.item.reading.attempt;
        state = (
          <span className="posting-failed" title={reason}>
            {say(READING_FAILED)}
            <span className="heard">
              {say(WHY)}
              {reason}
            </span>
          </span>
        );
        action = (
          <button aria-disabled={press.state === "asking"} onClick={readNow}>
            {say(RETRY)}
          </button>
        );
      } else {
        state = say(READING);
      }
      break;
  }
  const item = admission.kind === "admitted" ? admission.item.id : undefined;
  return (
    <li
      data-item={item}
      data-posting={posting.number}
      ref={row}
      tabIndex={-1}
      onKeyDown={actOnEnter}
    >
      <div className="posting" aria-current={item !== undefined && item === selected}>
        <span className="posting-title" title={posting.title}>
          {posting.title}
        </span>
        <small>
          <span>
            {published}
            {published !== false && " · "}
            {state}
          </span>
        </small>
      </div>
      {action}
      {press.state === "refused" && (
        <p className="status failed" role="alert">
          {say(NOT_READ)}
          {press.reason}
        </p>
      )}
    </li>
  );
}

// The press that brings older postings, while there are older ones than those read, and why the
// last time it was pressed it brought none.
export function OlderPostings({
  left,
  older,
  onOlder,
}: {
  left: number;
  older: OlderReading;
  onOlder: () => void;
}) {
  const say = useWords();
  return (
    <>
      {left > 0 && (
        <button
          className="older quiet"
          aria-disabled={older.state === "reading"}
          onClick={() => older.state !== "reading" && onOlder()}
        >
          {older.state === "reading"
            ? say(LOADING)
            : say(OLDER)(Math.min(left, POSTINGS_AT_A_TIME), left)}
        </button>
      )}
      {older.state === "failed" && (
        <p className="status failed" role="alert">
          {say(OLDER_UNREAD)}
          {older.reason}
        </p>
      )}
    </>
  );
}

// The postings read of a subscription, the newest first, as the feed lists them; or that the
// feed lists none now.
export function PostingList({
  subscription,
  postings,
  selected,
  seen,
  onPosting,
  onOpen,
}: {
  subscription: Subscription;
  postings: Posting[];
  selected: string | undefined;
  seen: ReadonlySet<string>;
  onPosting: (posting: Posting) => void;
  onOpen?: (item: ItemEntry) => void;
}) {
  const say = useWords();
  const now = useNow();
  if (postings.length === 0) {
    return <p className="status">{say(NO_POSTINGS)}</p>;
  }
  return (
    <ul className="postings" aria-label={say(POSTINGS)}>
      {postings.map((posting) => (
        <PostingRow
          key={posting.number}
          subscriptionId={subscription.id}
          posting={posting}
          selected={selected}
          seen={seen}
          now={now}
          onPosting={onPosting}
          onOpen={onOpen}
        />
      ))}
    </ul>
  );
}

