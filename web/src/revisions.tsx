import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import type { ItemRevisions, Revision } from "./client";
import { itemLink, revisionLink } from "./links";
import type { Loaded } from "./loading";
import { onPresses } from "./menu";
import { revisionName, revisionTold, whenRead } from "./revisionwords";
import { Sign } from "./sign";
import "./revisions.css";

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

// What a settled reading gave, once the revisions read since it settled are in: a new
// revision, the one the item held, or an earlier one again.
function settledText(
  rereading: Rereading & { state: "settled" },
  revisions: ItemRevisions,
): string | undefined {
  const holding = revisions.revisions.find((revision) => revision.number === revisions.current);
  if (holding?.document !== rereading.after) {
    return undefined;
  }
  if (rereading.after === rereading.before) {
    return `重新读取完了：内容没有变，仍是${revisionName(holding)}的版本。`;
  }
  if (rereading.known?.includes(rereading.after) === true) {
    return `重新读取完了：内容和${revisionName(holding)}的版本相同，现在显示的是它。`;
  }
  return `重新读取完了：得到了新的版本，${revisionTold(holding)}。`;
}

// The revisions of the item, as a control that says which one is on show and lists them all, each
// a link that opens it. The one the item holds now opens as the item's plain link does. Where the
// status line is narrow, as on a phone, the control leaves out when its revision was read, which
// the list tells of each.
function RevisionPicker({
  itemId,
  revisions,
  shown,
}: {
  itemId: string;
  revisions: ItemRevisions;
  shown: Revision;
}) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  const toggle = useRef<HTMLButtonElement>(null);
  const holder = useRef<HTMLDivElement>(null);
  const onShow = useRef<HTMLAnchorElement>(null);

  // Opened, the list takes the keyboard, and a press outside it closes it.
  useEffect(() => {
    if (!open) {
      return undefined;
    }
    onShow.current?.focus();
    return onPresses((target) => {
      if (!(target instanceof Node && holder.current?.contains(target))) {
        setOpen(false);
      }
    });
  }, [open]);

  function close(refocus: boolean) {
    setOpen(false);
    if (refocus) {
      toggle.current?.focus();
    }
  }

  function onKey(event: KeyboardEvent) {
    if (event.key === "Escape" && open) {
      event.preventDefault();
      close(true);
    }
  }

  const label = `${revisionName(shown)} · ${whenRead(shown)}`;
  const which = shown.number === revisions.current ? "现在的版本" : "较早的版本";
  const spoken = `版本：${label}，${which}。共 ${revisions.revisions.length} 个版本`;
  return (
    <div
      className="revision-picker"
      ref={holder}
      onKeyDown={onKey}
      onBlur={(event) => {
        if (!holder.current?.contains(event.relatedTarget)) {
          setOpen(false);
        }
      }}
    >
      <button
        ref={toggle}
        className="bare"
        aria-expanded={open}
        aria-controls={listId}
        aria-label={spoken}
        // A press leaves the keyboard in the list until the click closes it: Safari would take the
        // keyboard out of the list as the button goes down, which closes it, and the click would
        // open it again.
        onMouseDown={(event) => event.preventDefault()}
        onClick={() => (open ? close(true) : setOpen(true))}
      >
        {revisionName(shown)}
        <span className="when"> · {whenRead(shown)}</span>
        {shown.number !== revisions.current && <span className="earlier-mark">较早</span>}
        <Sign name="chevron" />
      </button>
      <ul id={listId} className="revision-list" hidden={!open} aria-label="这一篇的各次读取">
        {[...revisions.revisions].reverse().map((revision) => (
          <li key={revision.number}>
            <a
              ref={revision.number === shown.number ? onShow : undefined}
              href={
                revision.number === revisions.current
                  ? itemLink(itemId)
                  : revisionLink(itemId, revision.number)
              }
              aria-current={revision.number === shown.number ? "page" : undefined}
              onClick={() => close(false)}
            >
              <span>{revisionName(revision)}</span>
              <time dateTime={revision.read}>{whenRead(revision)}</time>
              {revision.number === revisions.current && (
                <span className="holding-mark">现在的版本</span>
              )}
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}

function revisionsRead({ revisions }: Revising): ItemRevisions | undefined {
  return revisions.state === "ready" ? revisions.value : undefined;
}

// The revisions to choose among, where there are more than one, and the one of them on show.
function choiceOf(
  revising: Revising,
): { revisions: ItemRevisions; shown: Revision } | undefined {
  const revisions = revisionsRead(revising);
  const shown = revisions?.revisions.find(
    (revision) => revision.document === revising.shownDocument,
  );
  return revisions !== undefined && revisions.revisions.length > 1 && shown !== undefined
    ? { revisions, shown }
    : undefined;
}

// Whether the status line has anything to say of the revisions.
export function tellsRevision(revising: Revising): boolean {
  return revising.earlier || choiceOf(revising) !== undefined;
}

// What the status line says of the revisions: which one is on show and the others, where there
// are others; and of an earlier one, that it can be read and not marked, and the way back, which
// so stay on show while the line above its text scrolls away.
export function RevisionChoice({ revising }: { revising: Revising }) {
  const choice = choiceOf(revising);
  const revisions = revisionsRead(revising);
  const holding = revisions?.revisions.find((revision) => revision.number === revisions.current);
  return (
    <>
      {choice !== undefined && (
        <RevisionPicker
          itemId={revising.itemId}
          revisions={choice.revisions}
          shown={choice.shown}
        />
      )}
      {revising.earlier && (
        <>
          <span className="read-only">只能阅读，不能标注</span>
          <a className="back-to-holding" href={itemLink(revising.itemId)}>
            回到现在的版本{holding === undefined ? "" : `（${revisionName(holding)}）`}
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
  const { revisions: loaded, rereading } = revising;
  const revisions = revisionsRead(revising);
  // Told once the document the reading gave is on show, not while the one before it stays.
  const told =
    rereading.state === "settled" &&
    revisions !== undefined &&
    revising.shownDocument === rereading.after
      ? settledText(rereading, revisions)
      : undefined;
  return (
    <>
      {rereading.state === "refused" && (
        <p className="reading-line failed" role="alert">
          没能开始重新读取：{rereading.reason}
        </p>
      )}
      {loaded.state === "failed" && (
        <p className="reading-line failed" role="alert">
          读不到这一篇的各次读取，不知道还有没有别的版本：{loaded.reason}
        </p>
      )}
      {revising.interrupted && (
        <p className="reading-line failed" role="alert">
          连接不上服务，正在重试…
        </p>
      )}
      {/* Stays in the page while it says nothing, so that what it comes to say is read out. */}
      <p className="reading-line told" role="status">
        {told}
        {told !== undefined && (
          <button className="bare" onClick={revising.onTold}>
            知道了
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
  return (
    <p className="earlier-line">
      这是这一篇较早的一次读取：{revisionTold(earlier)}
      。这里只显示它当时读到的原文，没有译文和原件。
    </p>
  );
}
