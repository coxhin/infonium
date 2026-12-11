import type { ReactNode } from "react";
import type { ItemRevisions, Revision } from "./client";
import { CANCEL, SERVICE_RETRYING } from "./commonwords";
import { itemLink, revisionLink } from "./links";
import type { Loaded } from "./loading";
import { Popup, useToggled, type Opening } from "./menu";
import { revisionName, revisionTold, whenRead } from "./revisionwords";
import { Chevron } from "./signs";
import { useWords, type Say, type Words } from "./words";
import "./revisions.css";

const UNCHANGED: Words<(name: string) => string> = {
  zh: (name) => `重新读取完了：内容没有变，仍是${name}的版本。`,
  en: (name) => `Reading again is done: nothing has changed, and this is still ${name}.`,
};
const SAME_AS: Words<(name: string) => string> = {
  zh: (name) => `重新读取完了：内容和${name}的版本相同，现在显示的是它。`,
  en: (name) => `Reading again is done: the content is that of ${name}, which is now shown.`,
};
const NEW_REVISION: Words<(told: string) => string> = {
  zh: (told) => `重新读取完了：得到了新的版本，${told}。`,
  en: (told) => `Reading again is done: it gave a new revision, ${told}.`,
};
const CURRENT: Words = { zh: "现在的版本", en: "the current revision" };
const EARLIER: Words = { zh: "较早的版本", en: "an earlier revision" };
const PICKED: Words<(name: string, when: string, which: string, count: number) => string> = {
  zh: (name, when, which, count) => `版本：${name} · ${when}，${which}。共 ${count} 个版本`,
  en: (name, when, which, count) =>
    `${name} · ${when}, ${which}. ${count === 1 ? "1 revision" : `${count} revisions`} in all`,
};
const EARLIER_MARK: Words = { zh: "较早", en: "Earlier" };
const REVISIONS_MENU: Words = { zh: "这一篇的各次读取", en: "Revisions of this item" };
const CURRENT_MARK: Words = { zh: "现在的版本", en: "Current" };
const READ_ONLY: Words = { zh: "只能阅读，不能标注", en: "Read only, cannot be marked" };
const BACK_TO_CURRENT: Words = { zh: "回到现在的版本", en: "Back to the current revision" };
const NAMED_AFTER: Words<(name: string) => string> = {
  zh: (name) => `（${name}）`,
  en: (name) => ` (${name})`,
};
const UNSTARTED: Words<(reason: string) => string> = {
  zh: (reason) => `没能开始重新读取：${reason}`,
  en: (reason) => `Reading again could not start: ${reason}`,
};
const REVISIONS_UNREAD: Words<(reason: string) => string> = {
  zh: (reason) => `读不到这一篇的各次读取，不知道还有没有别的版本：${reason}`,
  en: (reason) =>
    `The revisions of this item could not be read, so whether there are others is not known: ${reason}`,
};
const UNDERSTOOD: Words = { zh: "知道了", en: "OK" };
export const READ_AGAIN: Words = { zh: "重新读取", en: "Read again" };
export const READING_AGAIN: Words = { zh: "正在重新读取…", en: "Reading again…" };
const CONFIRM_READING_AGAIN: Words = { zh: "确认重新读取", en: "Confirm reading again" };
const START_READING_AGAIN: Words = { zh: "开始重新读取", en: "Start reading again" };
const WHAT_HAPPENS: Words = {
  zh:
    "重新读取会再次抓取这一篇的网页，或从保存的文件再读一遍；PDF 和录音可能需要几分钟。" +
    "读取期间这里仍显示现在的内容。读完后若内容有变，会成为新的版本，已做的高亮会在新的内容里重新查找。",
  en:
    "Reading again fetches this item's web page again, or reads the kept file again; a PDF or a " +
    "recording may take a few minutes. Meanwhile the current content stays here. If the reading " +
    "brings changes, it becomes a new revision, and your highlights are looked for again in it.",
};
const EARLIER_LINE: Words<(told: string) => ReactNode> = {
  zh: (told) => (
    <>
      这是这一篇较早的一次读取：{told}
      。这里只显示它当时读到的原文，没有译文和原件。
    </>
  ),
  en: (told) => (
    <>
      This is an earlier reading of this item: {told}. Only the source as it was read then is
      shown here, with no translation and no original.
    </>
  ),
};

// Where a reading of the item that the reader started, or found under way, stands as the head
// tells it: being asked for, refused, under way from the document the item held and the
// documents its revisions held (not yet known of a reading found under way before its
// revisions are read), or settled into a document, which is told once and then let go.
export type Rereading =
  | { state: "idle" }
  | { state: "asking" }
  | { state: "refused"; reason: string }
  | { state: "reading"; before: string; known: string[] | undefined }
  | { state: "settled"; before: string; known: string[] | undefined; after: string };

export const NOT_REREADING: Rereading = { state: "idle" };

// What the reader tells and offers of the item's revisions, and the document on show: the choice
// of a revision in the status line, the offer to read the source again under Aa, and what is told
// once, in lines under the bar.
export type Revising = {
  itemId: string;
  revisions: Loaded<ItemRevisions>;
  shownDocument: string;
  earlier: boolean;
  underway: boolean;
  interrupted: boolean;
  rereading: Rereading;
  onReadAgain: () => void;
  onTold: () => void;
};

// Whether a reading of the item is under way, or being asked for, so that none can be started.
export function isRereading({ underway, rereading }: Revising): boolean {
  return underway || rereading.state === "asking" || rereading.state === "reading";
}

export type ReadAgain = { underway: boolean; start: () => void };

export function ReadAgainQuestion({
  opening,
  onLeave,
  onCancel,
  onConfirm,
}: {
  opening: Opening;
  onLeave: (refocus: boolean) => void;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const say = useWords();
  return (
    <Popup opening={opening} role="dialog" label={say(CONFIRM_READING_AGAIN)} onLeave={onLeave}>
      <p>{say(WHAT_HAPPENS)}</p>
      <div className="choices">
        <button className="primary" data-autofocus onClick={onConfirm}>
          {say(START_READING_AGAIN)}
        </button>
        <button className="quiet" onClick={onCancel}>
          {say(CANCEL)}
        </button>
      </div>
    </Popup>
  );
}

// What a settled reading gave, once the revisions read since it settled are in: a new
// revision, the one the item held, or an earlier one again.
function settledText(
  rereading: Rereading & { state: "settled" },
  revisions: ItemRevisions,
  say: Say,
): string | undefined {
  const holding = revisions.revisions.find((revision) => revision.number === revisions.current);
  if (holding?.document !== rereading.after) {
    return undefined;
  }
  if (rereading.after === rereading.before) {
    return say(UNCHANGED)(revisionName(holding, say));
  }
  if (rereading.known?.includes(rereading.after) === true) {
    return say(SAME_AS)(revisionName(holding, say));
  }
  return say(NEW_REVISION)(revisionTold(holding, say));
}

// The revisions of the item, as a control that says which one is on show and opens a menu of them
// all, each a link that opens it. The one the item holds now opens as the item's plain link does.
// Where the status line is narrow, as on a phone, the control leaves out when its revision was
// read, which the menu tells of each.
function RevisionPicker({
  itemId,
  revisions,
  shown,
}: {
  itemId: string;
  revisions: ItemRevisions;
  shown: Revision;
}) {
  const say = useWords();
  const { control, opening, leave } = useToggled("left");
  const name = revisionName(shown, say);
  const when = whenRead(shown, say);
  const which = say(shown.number === revisions.current ? CURRENT : EARLIER);
  return (
    <>
      <button
        className="revision-picker bare"
        aria-haspopup="menu"
        aria-label={say(PICKED)(name, when, which, revisions.revisions.length)}
        {...control}
      >
        {name}
        <span className="when"> · {when}</span>
        {shown.number !== revisions.current && (
          <span className="earlier-mark">{say(EARLIER_MARK)}</span>
        )}
        <Chevron />
      </button>
      {opening !== undefined && (
        <Popup opening={opening} role="menu" label={say(REVISIONS_MENU)} onLeave={leave}>
          {[...revisions.revisions].reverse().map((revision) => (
            <a
              key={revision.number}
              className="revision"
              role="menuitem"
              tabIndex={-1}
              data-autofocus={revision === shown ? "" : undefined}
              href={
                revision.number === revisions.current
                  ? itemLink(itemId)
                  : revisionLink(itemId, revision.number)
              }
              aria-current={revision === shown ? "page" : undefined}
              onClick={() => leave(true)}
            >
              <span>{revisionName(revision, say)}</span>
              <time dateTime={revision.read}>{whenRead(revision, say)}</time>
              {revision.number === revisions.current && (
                <span className="holding-mark">{say(CURRENT_MARK)}</span>
              )}
            </a>
          ))}
        </Popup>
      )}
    </>
  );
}

function revisionsRead({ revisions }: Revising): ItemRevisions | undefined {
  return revisions.state === "ready" ? revisions.value : undefined;
}

// What the status line tells of the revisions, if anything: which one is on show and the others,
// where there are others; and of an earlier one, that it can be read and not marked, and the way
// back, which so stay on show while the line above its text scrolls away.
export function toldOfRevision(revising: Revising, say: Say): ReactNode {
  const { itemId, earlier, shownDocument } = revising;
  const revisions = revisionsRead(revising);
  const shown = revisions?.revisions.find((revision) => revision.document === shownDocument);
  const holding = revisions?.revisions.find((revision) => revision.number === revisions.current);
  const several = revisions !== undefined && revisions.revisions.length > 1 && shown !== undefined;
  if (!several && !earlier) {
    return undefined;
  }
  return (
    <>
      {several && <RevisionPicker itemId={itemId} revisions={revisions} shown={shown} />}
      {earlier && (
        <>
          <span className="read-only">{say(READ_ONLY)}</span>
          <a className="back-to-holding" href={itemLink(itemId)}>
            {say(BACK_TO_CURRENT)}
            {holding === undefined ? "" : say(NAMED_AFTER)(revisionName(holding, say))}
          </a>
        </>
      )}
    </>
  );
}

// What is told once of the revisions, each as a line under the bar: why a reading could not
// start; why the revisions could not be read; that the watch of a reading has lost the service
// and is trying again, as the library says it; and what the last reading gave.
export function RevisionLines({ revising }: { revising: Revising }) {
  const say = useWords();
  const { revisions: loaded, rereading } = revising;
  const revisions = revisionsRead(revising);
  // Told once the document the reading gave is on show, not while the one before it stays.
  const told =
    rereading.state === "settled" &&
    revisions !== undefined &&
    revising.shownDocument === rereading.after
      ? settledText(rereading, revisions, say)
      : undefined;
  const failures = [
    rereading.state === "refused" && say(UNSTARTED)(rereading.reason),
    loaded.state === "failed" && say(REVISIONS_UNREAD)(loaded.reason),
    revising.interrupted && say(SERVICE_RETRYING),
  ];
  return (
    <>
      {failures.map(
        (failure, index) =>
          failure && (
            <p key={index} className="reading-line failed" role="alert">
              {failure}
            </p>
          ),
      )}
      {/* Stays in the page while it says nothing, so that what it comes to say is read out. */}
      <p className="reading-line told" role="status">
        {told}
        {told !== undefined && (
          <button className="bare" onClick={revising.onTold}>
            {say(UNDERSTOOD)}
          </button>
        )}
      </p>
    </>
  );
}

// The line above an earlier revision's text: which reading it is and of when, and that it shows
// the text only. The way back, and that it cannot be marked, are in the status line, which stays
// on show while the line scrolls away.
export function EarlierLine({ earlier }: { earlier: Revision }) {
  const say = useWords();
  return <p className="earlier-line">{say(EARLIER_LINE)(revisionTold(earlier, say))}</p>;
}
