import { useId, useLayoutEffect, useRef, useState } from "react";
import type { Flash, FlashCause } from "./client";
import { RETRY, SERVICE_RETRYING } from "./commonwords";
import { settingsLink } from "./links";
import { Parts } from "./parts";
import { usePress } from "./pressing";
import type { ListView } from "./remembered";
import { boldPieces, StatementWords } from "./statementwords";
import { useWords, type Words } from "./words";
import "./flashview.css";
import "./heard.css";

// The flash view of the reading space's lists: the switch at a list's head between titles and
// flashes; under the title of each row whose item is read in, its flash, or how its flash stands
// with the press that asks for it; and at the list's top, while 自动写快讯 is off, how many rows
// of the page have no flash, with the press that asks for them all.

const VIEW: Words = { zh: "列表显示", en: "The list shows" };
const VIEWS: Record<ListView, Words> = {
  titles: { zh: "标题", en: "Titles" },
  flashes: { zh: "快讯", en: "Flashes" },
};
const WRITE: Words = { zh: "写快讯", en: "Write flash" };
const QUEUED: Words = { zh: "排队中", en: "Queued" };
const WRITING: Words = { zh: "正在写快讯…", en: "Writing the flash…" };
const NOT_WRITTEN: Record<FlashCause, Words> = {
  busy: {
    zh: "没写成：模型忙，三次都没排上。",
    en: "Not written: the model was busy at all three attempts.",
  },
  unreachable: { zh: "没写成：连不上模型。", en: "Not written: the model could not be reached." },
  refused: {
    zh: "没写成：模型拒绝了这个请求。",
    en: "Not written: the model refused the request.",
  },
  unusable: {
    zh: "没写成：模型的回答用不上。",
    en: "Not written: the model's answers could not be used.",
  },
  failed: { zh: "没写成：出了错。", en: "Not written: something went wrong." },
};
const WHY: Words = { zh: "原因：", en: "Why: " };
const NOT_QUEUED: Words = { zh: "没有排进队：", en: "Not queued: " };
const QUEUED_NOW: Words = { zh: "已排进队，等着写快讯。", en: "Queued for its flash." };
const PAGE_MISSING: Words<(count: number) => string> = {
  zh: (count) => `这一页有 ${count} 篇没写快讯`,
  en: (count) =>
    count === 1 ? "1 item on this page has no flash" : `${count} items on this page have no flash`,
};
const PAGE_UNDERWAY: Words<(count: number) => string> = {
  zh: (count) => `这一页有 ${count} 篇在排队写快讯`,
  en: (count) =>
    count === 1
      ? "1 item on this page is waiting for its flash"
      : `${count} items on this page are waiting for their flashes`,
};
const WRITE_THESE: Words<(count: number) => string> = {
  zh: (count) => `写这 ${count} 篇`,
  en: (count) => (count === 1 ? "Write it" : `Write these ${count}`),
};
const TO_SETTINGS: Words = { zh: "去设置", en: "Settings" };
const UNREAD: Words = { zh: "读不到快讯：", en: "The flashes could not be read: " };
const TO_SETTINGS_TITLE: Words = {
  zh: "在设置里打开「自动写快讯」",
  en: "Turn on Write flashes automatically in the settings",
};
// A sentence that ends in a mark of its own, as Chinese ones do, is followed by the next with no
// space between them.
const ENDS_UNSPACED = /[　-〿㐀-鿿＀-￯]$/;

// The switch between the two views of every list of the reading space, at its head.
export function ListViewSwitch({
  view,
  onChoose,
}: {
  view: ListView;
  onChoose: (view: ListView) => void;
}) {
  const say = useWords();
  const labelId = useId();
  return (
    <div className="list-views">
      <span id={labelId} className="heard">
        {say(VIEW)}
      </span>
      <Parts
        labelledBy={labelId}
        parts={(["titles", "flashes"] as const).map((each) => ({
          value: each,
          name: say(VIEWS[each]),
        }))}
        chosen={view}
        onChoose={onChoose}
      />
    </div>
  );
}

// A flash written, its statements run on as one paragraph, the words its writer marked in bold.
export function FlashText({ statements }: { statements: string[] }) {
  return (
    <span className="flash-text" dir="auto">
      {statements.map((statement, index) => (
        <span key={index}>
          {index > 0 && !ENDS_UNSPACED.test(statements[index - 1] ?? "") && " "}
          <StatementWords words={boldPieces(statement)} />
        </span>
      ))}
    </span>
  );
}

// How a row's flash stands where it is not written: the press that asks for it; that it waits in
// the queue; that it is being written; or why it failed, in the danger colour, with the press
// that asks for it again. A press the service did not take says why beside it. Once the flash is
// asked for, the press makes way for how it stands, and the list hands the keyboard to the row's
// link; a sentence that only a screen reader hears says it was queued.
export function FlashLine({
  itemId,
  flash,
  onAsk,
}: {
  itemId: string;
  flash: Exclude<Flash, { kind: "written" }>;
  onAsk: (itemId: string) => Promise<void>;
}) {
  const say = useWords();
  const { press, ask } = usePress();
  const [queued, setQueued] = useState(false);
  const asking = press.state === "asking";

  function askIt() {
    ask(
      () => onAsk(itemId),
      () => setQueued(true),
    );
  }

  let standing;
  switch (flash.kind) {
    case "unwritten":
      standing = (
        <button className="chip" aria-disabled={asking} onClick={askIt}>
          {say(WRITE)}
        </button>
      );
      break;
    case "queued":
      standing = <span className="flash-state">{say(QUEUED)}</span>;
      break;
    case "writing":
      standing = (
        <span className="flash-state">
          <span className="flash-turning" aria-hidden="true" />
          {say(WRITING)}
        </span>
      );
      break;
    case "failed":
      standing = (
        <>
          <span className="flash-failed" title={flash.reason}>
            {say(NOT_WRITTEN[flash.cause])}
            <span className="heard">
              {say(WHY)}
              {flash.reason}
            </span>
          </span>
          <button className="chip" aria-disabled={asking} onClick={askIt}>
            {say(RETRY)}
          </button>
        </>
      );
      break;
  }
  return (
    <div className="flash-line">
      {standing}
      {press.state === "refused" && (
        <span className="flash-failed" role="alert">
          {say(NOT_QUEUED)}
          {press.reason}
        </span>
      )}
      <span className="heard" role="status">
        {queued && flash.kind !== "unwritten" && flash.kind !== "failed" && say(QUEUED_NOW)}
      </span>
    </div>
  );
}

// The line at a list's top while 自动写快讯 is off and rows of the page have no flash: how many,
// the press that asks for all of them, in the order the list shows them, and the way to the
// setting. Once they are asked for, the line says how many of the page's flashes are on their way
// until none is, and takes the keyboard from the press, which is gone; as it goes, the list takes
// the keyboard where it was in the line.
export function FlashPageLine({
  missing,
  underway,
  onAsk,
  onLeft,
}: {
  missing: readonly string[];
  // How many rows of the page have a flash waiting in the queue or being written.
  underway: number;
  onAsk: (itemIds: readonly string[]) => Promise<void>;
  onLeft: () => void;
}) {
  const say = useWords();
  const { press, ask } = usePress();
  const [asked, setAsked] = useState(false);
  const line = useRef<HTMLDivElement>(null);
  // Whether the keyboard is in the line.
  const held = useRef(false);
  const shown = missing.length > 0 || (asked && underway > 0);

  useLayoutEffect(() => {
    if (shown) {
      return;
    }
    setAsked(false);
    if (held.current) {
      held.current = false;
      onLeft();
    }
  });

  if (!shown) {
    return null;
  }
  return (
    <div
      ref={line}
      className="flash-page-line"
      tabIndex={-1}
      onFocus={() => {
        held.current = true;
      }}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) {
          held.current = false;
        }
      }}
    >
      <span>
        {missing.length > 0 ? say(PAGE_MISSING)(missing.length) : say(PAGE_UNDERWAY)(underway)}
      </span>
      <span className="flash-page-presses">
        {missing.length > 0 && (
          <button
            className="chip"
            aria-disabled={press.state === "asking"}
            onClick={() => {
              const named = [...missing];
              ask(
                () => onAsk(named),
                () => {
                  setAsked(true);
                  if (held.current) {
                    line.current?.focus({ preventScroll: true });
                  }
                },
              );
            }}
          >
            {say(WRITE_THESE)(missing.length)}
          </button>
        )}
        <a href={settingsLink("reading")} title={say(TO_SETTINGS_TITLE)}>
          {say(TO_SETTINGS)}
        </a>
      </span>
      {press.state === "refused" && (
        <span className="flash-failed" role="alert">
          {say(NOT_QUEUED)}
          {press.reason}
        </span>
      )}
    </div>
  );
}

// What a list says over its rows while their flashes cannot be read: why, as the service said in
// refusing them, or that it does not answer and they are read again soon; with the press that
// reads them again now.
export function FlashesUnread({
  reason,
  onRetry,
}: {
  reason: string | undefined;
  onRetry: () => void;
}) {
  const say = useWords();
  return (
    <p className="status failed">
      {say(UNREAD)}
      {reason ?? say(SERVICE_RETRYING)}
      <button onClick={onRetry}>{say(RETRY)}</button>
    </p>
  );
}
