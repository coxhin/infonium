import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { kept } from "./browserkeeping";
import {
  assessCollection,
  digestWritings,
  readCollection,
  readWorkDigest,
  pendingWorkDigest,
  writeWorkDigest,
  type Collection,
  type WorkDigest,
  readDigestStyles,
  readDigests,
  writeDigest,
  type ChosenStyle,
  type Digest,
  type DigestStyle,
  type DigestWriting,
  type Statement,
  type StyleOffer,
  type WritingEnd,
} from "./client";
import { ADD_TO_NOTE, CANCEL, RETRY } from "./commonwords";
import { useComingIn, type ComingIn } from "./comingin";
import {
  Citations,
  citationNumbers,
  LostCitations,
  NUMBERS_APPEARING,
  Spent,
  type CitationNumbers,
  type Citing,
} from "./citing";
import { onFlashWritten, tellFlashBegun, tellFlashesChanged } from "./listflashes";
import { reasonOf, useLoaded } from "./loading";
import { MenuItem, Popup, useToggled } from "./menu";
import { NOTE_GUTTER, NoteDown, statementTaking } from "./notedown";
import { Chevron, Sign } from "./signs";
import { boldPieces, StatementWords } from "./statementwords";
import { ToSettings } from "./tosettings";
import { useOneColumn } from "./windowwidth";
import { FORMAT_LANGUAGES, useWords, type Words } from "./words";
import "./digest.css";

const CUSTOM = "custom" satisfies DigestStyle;
// The 快讯 style, whose digest is the item's flash in the reading space's lists.
const FLASH = "flash" satisfies DigestStyle;
// The most characters a custom style's instructions may have, as the service holds them to.
const CUSTOM_INSTRUCTIONS_CHARACTERS = 2000;
const SAID_SOMETHING = /\S/;
// What the reader chose last, kept with the browser as the models chosen are: the style on
// show, and the instructions of the custom style last written.
const KEPT_STYLE = kept("digestStyle");
const KEPT_INSTRUCTIONS = kept("customInstructions");

const NOTE_STATEMENT: Words = {
  zh: `${ADD_TO_NOTE.zh}：这句摘要`,
  en: `${ADD_TO_NOTE.en}: this sentence of the digest`,
};
const INSTRUCTIONS: Words = { zh: "自定义摘要的要求", en: "Instructions for the custom digest" };
const INSTRUCTIONS_EXAMPLE: Words = {
  zh: "例如：按时间顺序列出文中的事件，每条以日期开头",
  en: "For example: list the events of the text in order of time, each beginning with its date",
};
const WRITE: Words = { zh: "生成", en: "Write" };
const WRITTEN_BY: Words = { zh: "按这些要求生成：", en: "Written to these instructions:" };
const CHANGE_INSTRUCTIONS: Words = { zh: "修改要求", en: "Change instructions" };
const WRITING_FAILED: Words = { zh: "生成失败：", en: "Writing failed: " };
const LAST_WRITE_FAILED: Words = { zh: "上次生成失败", en: "Last attempt failed" };
const WRITING: Words<(style: string) => string> = {
  zh: (style) => `正在生成「${style}」摘要…`,
  en: (style) => `Writing the “${style}” digest…`,
};
const MORE_STYLES: Words = { zh: "＋ 风格", en: "+ Style" };
const OTHER_STYLES: Words = { zh: "其他风格", en: "Other styles" };
const NO_DIGEST: Words = {
  zh: "还没有摘要。选一种风格生成：",
  en: "No digest yet. Choose a style to write one:",
};
const STYLES: Words = { zh: "摘要风格", en: "Digest styles" };
const WRITTEN: Words<(description: string) => string> = {
  zh: (description) => `${description}（已生成）`,
  en: (description) => `${description} (written)`,
};
const WRITE_AGAIN: Words = { zh: "重新生成", en: "Write again" };
const REWRITE: Words = { zh: "重写", en: "Rewrite" };
const READING_DIGESTS: Words = { zh: "正在读取摘要…", en: "Reading the digests…" };
const DIGESTS_UNREAD: Words = { zh: "读不到摘要：", en: "The digests could not be read: " };
const FLASH_UNREAD: Words = {
  zh: "读不到刚写好的快讯：",
  en: "The flash just written could not be read: ",
};

// The service offers the same styles until it starts again, so they are asked for once; a
// failure is asked again the next time.
let stylesOffered: Promise<StyleOffer[]> | undefined;

function offeredStyles(): Promise<StyleOffer[]> {
  stylesOffered ??= readDigestStyles().catch((error: unknown) => {
    stylesOffered = undefined;
    throw error;
  });
  return stylesOffered;
}

function characterCount(text: string): number {
  return [...text].length;
}

function Sentence({
  itemId,
  statement,
  numberOf,
  citing,
}: {
  itemId: string;
  statement: Statement;
  numberOf: CitationNumbers;
  citing: Citing;
}) {
  const say = useWords();
  // The citations and the mark that puts the statement into a note stay on the line of the
  // statement's last words.
  return (
    <>
      <StatementWords words={boldPieces(statement.text)} />
      <span className="sentence-end">
        <Citations
          anchors={statement.anchors}
          numberOf={numberOf}
          citing={citing}
          titleOf={(anchor) => anchor.quote}
          onPoint={(anchor) => citing.point([anchor])}
        />
        <LostCitations statement={statement} citesAll />
        <NoteDown
          taking={statementTaking([statement], () => itemId, boldPieces)}
          label={say(NOTE_STATEMENT)}
          shape="mark"
        />
      </span>
    </>
  );
}

// A digest's sections: a list shows its statements one under another, a paragraph runs them
// on, each followed by its citations.
function DigestBody({
  itemId,
  digest,
  citing,
  appearing,
}: {
  itemId: string;
  digest: WorkDigest;
  citing: Citing;
  appearing: ComingIn;
}) {
  const numberOf = useMemo(
    () => citationNumbers(digest.sections.flatMap((section) => section.statements)),
    [digest],
  );
  return (
    <>
      {digest.sections.map((section, sectionIndex) => (
        <section key={sectionIndex} ref={appearing.carrier} className={appearing.className}>
          {section.title !== "" && <h2>{section.title}</h2>}
          {section.form === "paragraph" ? (
            <p className="running">
              {section.statements.map((statement, statementIndex) => (
                <span key={statementIndex} className="sentence">
                  <Sentence
                    itemId={itemId}
                    statement={statement}
                    numberOf={numberOf}
                    citing={citing}
                  />
                </span>
              ))}
            </p>
          ) : (
            <ul>
              {section.statements.map((statement, statementIndex) => (
                <li key={statementIndex} className={NOTE_GUTTER}>
                  <Sentence
                    itemId={itemId}
                    statement={statement}
                    numberOf={numberOf}
                    citing={citing}
                  />
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}
      <Spent spent={digest} />
    </>
  );
}

// The reader's own instructions for the digest they want, with how much of the limit they
// take, and the button that writes them.
function InstructionsBox({
  text,
  disabled,
  onChange,
  onWrite,
  onCancel,
}: {
  text: string;
  disabled: boolean;
  onChange: (text: string) => void;
  onWrite: (instructions: string) => void;
  onCancel: (() => void) | undefined;
}) {
  const say = useWords();
  const format = say(FORMAT_LANGUAGES);
  const count = characterCount(text);
  const over = count > CUSTOM_INSTRUCTIONS_CHARACTERS;
  return (
    <div className="instructions-box">
      <textarea
        aria-label={say(INSTRUCTIONS)}
        placeholder={say(INSTRUCTIONS_EXAMPLE)}
        value={text}
        rows={4}
        onChange={(event) => onChange(event.target.value)}
      />
      <div className="instructions-foot">
        <span className={over ? "count over" : "count"} aria-live="polite">
          {count.toLocaleString(format)} / {CUSTOM_INSTRUCTIONS_CHARACTERS.toLocaleString(format)}
        </span>
        {onCancel !== undefined && (
          <button className="quiet" onClick={onCancel}>
            {say(CANCEL)}
          </button>
        )}
        <button
          className="write primary"
          disabled={disabled || over || !SAID_SOMETHING.test(text)}
          onClick={() => onWrite(text)}
        >
          {say(WRITE)}
        </button>
      </div>
    </div>
  );
}

// What the custom digest on show was written by, and the way to change it and write it again:
// the box is open while it holds the reader's draft. After a writing that failed, it opens with
// the instructions that writing sent.
function KeptInstructions({
  instructions,
  failedInstructions,
  draft,
  disabled,
  onDraft,
  onWrite,
}: {
  instructions: string;
  failedInstructions: string | undefined;
  draft: string | undefined;
  disabled: boolean;
  onDraft: (draft: string | undefined) => void;
  onWrite: (instructions: string) => void;
}) {
  const say = useWords();
  if (draft !== undefined) {
    return (
      <InstructionsBox
        text={draft}
        disabled={disabled}
        onChange={onDraft}
        onWrite={onWrite}
        onCancel={() => onDraft(undefined)}
      />
    );
  }
  return (
    <div className="kept-instructions">
      <span className="label">{say(WRITTEN_BY)}</span>
      <p>{instructions}</p>
      <button
        className="quiet"
        disabled={disabled}
        onClick={() => onDraft(failedInstructions ?? instructions)}
      >
        {say(CHANGE_INSTRUCTIONS)}
      </button>
    </div>
  );
}

// One style in the panel: its digest when one is kept, or what it holds and the way to write
// it; while it is written, that it is. A digest that lands while the panel is on show has its
// numbers appear. What writes a kept digest again stands in the row of styles.
function StylePane({
  itemId,
  offer,
  digest,
  writing,
  draft,
  citing,
  onWrite,
  onDraft,
}: {
  itemId: string;
  offer: StyleOffer;
  digest: Digest | undefined;
  writing: DigestWriting | undefined;
  draft: string | undefined;
  citing: Citing;
  onWrite: (asked: ChosenStyle) => void;
  onDraft: (draft: string | undefined) => void;
}) {
  const say = useWords();
  const appearing = useComingIn(NUMBERS_APPEARING);
  const drawnDigest = useRef(digest);
  useLayoutEffect(() => {
    if (digest !== drawnDigest.current && digest !== undefined) {
      appearing.begin();
    }
    drawnDigest.current = digest;
  }, [digest]);
  const style = offer.id;
  const busy = writing?.state === "writing";
  const failedInstructions =
    writing?.state === "failed" && writing.asked.style === CUSTOM
      ? writing.asked.instructions
      : undefined;
  // Writing the draft in the box sends it, so the box holds it no longer.
  const writeDraft = (instructions: string) => {
    onDraft(undefined);
    onWrite({ style: CUSTOM, instructions });
  };
  return (
    <>
      {writing?.state === "failed" && (
        <p className="status failed">
          {say(WRITING_FAILED)}
          {writing.reason}
          <ToSettings reason={writing.reason} />
        </p>
      )}
      {busy ? (
        <p className="status">{say(WRITING)(say(offer.name))}</p>
      ) : digest === undefined ? (
        <div className="unwritten">
          <p className="description">{say(offer.description)}</p>
          {style === CUSTOM ? (
            <InstructionsBox
              text={draft ?? failedInstructions ?? KEPT_INSTRUCTIONS.read() ?? ""}
              disabled={busy}
              onChange={onDraft}
              onWrite={writeDraft}
              onCancel={undefined}
            />
          ) : (
            <button className="write" onClick={() => onWrite({ style })}>
              {say(WRITE)}
            </button>
          )}
        </div>
      ) : (
        <>
          {digest.instructions !== null && (
            <KeptInstructions
              instructions={digest.instructions}
              failedInstructions={failedInstructions}
              draft={draft}
              disabled={busy}
              onDraft={onDraft}
              onWrite={writeDraft}
            />
          )}
          <DigestBody itemId={itemId} digest={digest} citing={citing} appearing={appearing} />
        </>
      )}
    </>
  );
}

// On a phone the current style opens a menu of all styles, leaving room to rewrite
// the one on show. In a wide window only styles left out of the row are in the menu.
// Choosing a style here never asks for a new digest.
function StyleMenu({
  styles,
  onChoose,
  current,
}: {
  styles: StyleOffer[];
  onChoose: (style: DigestStyle) => void;
  current?: {
    offer: StyleOffer;
    kept: ReadonlyMap<DigestStyle, Digest>;
    writings: ReadonlyMap<DigestStyle, DigestWriting>;
  };
}) {
  const say = useWords();
  const { control, opening, leave } = useToggled("left");
  const label = say(current ? STYLES : OTHER_STYLES);

  function description(style: StyleOffer): string {
    const state = current?.writings.get(style.id)?.state;
    if (state === "writing") {
      return say(WRITING)(say(style.name));
    }
    if (state === "failed") {
      return say(LAST_WRITE_FAILED);
    }
    const text = say(style.description);
    return current?.kept.has(style.id) ? say(WRITTEN)(text) : text;
  }

  return (
    <>
      <button
        className={current ? "chosen-style quiet" : "more-styles chip"}
        aria-haspopup="menu"
        {...control}
      >
        {current ? say(current.offer.name) : say(MORE_STYLES)}
        {current && <Chevron />}
      </button>
      {opening !== undefined && (
        <Popup opening={opening} role="menu" label={label} onLeave={leave}>
          <p className="menu-heading" aria-hidden="true">
            {label}
          </p>
          {styles.map((style) => (
            <MenuItem
              key={style.id}
              checked={current && current.offer.id === style.id}
              focusOnOpen={current?.offer.id === style.id}
              onChoose={() => {
                leave(true);
                // With the last of these styles in the row the press goes, and the keyboard to the
                // first of the row.
                if (!current && styles.length === 1) {
                  opening.opener.parentElement?.querySelector("button")?.focus();
                }
                onChoose(style.id);
              }}
            >
              <span className="style-offer">
                <span className="name">{say(style.name)}</span>
                <span className="description">{description(style)}</span>
              </span>
            </MenuItem>
          ))}
        </Popup>
      )}
    </>
  );
}

// The digests of the open item. Nothing is written until the reader chooses a style: with none
// kept, being written or failed, the styles are offered, and a press of one writes it.
// Otherwise the style chosen last is on show if it is one of those, or else the one written
// last, or else one being written or failed, under a row of those styles and the one on show.
function Digests({
  onWrite,
  documentId,
  current,
  itemId,
  model,
  citing,
  styles,
  keptAtFirst,
  writingsAtFirst,
}: {
  itemId: string;
  documentId: string;
  current: boolean;
  model: string | undefined;
  citing: Citing;
  styles: StyleOffer[];
  keptAtFirst: Digest[];
  writingsAtFirst: ReadonlyMap<DigestStyle, DigestWriting>;
  onWrite: (() => void) | undefined;
}) {
  const say = useWords();
  const oneColumn = useOneColumn();
  const [kept, setKept] = useState(
    () => new Map(keptAtFirst.map((digest) => [digest.style, digest])),
  );
  const [writings, setWritings] = useState(() => new Map(writingsAtFirst));
  const [picked, setPicked] = useState<DigestStyle>();
  // The custom instructions the reader has in the box and has not sent, which stay while
  // another style is looked at.
  const [draft, setDraft] = useState<string>();

  // A writing ends in its digest, which goes among those kept whenever it arrives, or in a
  // failure, which shows in its style's place.
  function follow(style: DigestStyle, end: Promise<WritingEnd>) {
    end.then((ended) => {
      if (ended.state === "written") {
        setKept((before) => new Map(before).set(style, ended.digest));
        setWritings((before) => {
          const after = new Map(before);
          after.delete(style);
          return after;
        });
      } else {
        setWritings((before) => new Map(before).set(style, ended));
      }
    });
  }

  // The writings under way when the digests kept were read, which another view of the item
  // began, are followed from the start, so that one that ended meanwhile lands as well.
  useEffect(() => {
    for (const [style, writing] of writingsAtFirst) {
      if (writing.state === "writing") {
        follow(style, writing.end);
      }
    }
  }, []);

  // A flash of the item that a list saw written, as one the queue wrote, is its 快讯 here. Where
  // the digests cannot be read for it, the column says why, with the press that reads them again.
  const [flashUnread, setFlashUnread] = useState<string>();
  function readFlash() {
    setFlashUnread(undefined);
    readDigests(itemId, documentId).then(
      (digests) => {
        const flash = digests.find((digest) => digest.style === FLASH);
        if (flash !== undefined) {
          setKept((before) =>
            before.get(FLASH)?.written === flash.written
              ? before
              : new Map(before).set(FLASH, flash),
          );
        }
      },
      (error: unknown) => setFlashUnread(reasonOf(error)),
    );
  }
  useEffect(
    () =>
      onFlashWritten((written) => {
        if (current && written === itemId) {
          readFlash();
        }
      }),
    [current, itemId, documentId],
  );
  const flashUnreadLine = flashUnread !== undefined && (
    <p className="status failed">
      {say(FLASH_UNREAD)}
      {flashUnread}
      <button onClick={readFlash}>{say(RETRY)}</button>
    </p>
  );

  function choose(style: DigestStyle) {
    KEPT_STYLE.keep(style);
    setPicked(style);
  }

  // The chips of the digest that is written anew are gone, so the passage one of them showed
  // is taken off show with them.
  function write(asked: ChosenStyle) {
    onWrite?.();
    if (asked.style === CUSTOM) {
      KEPT_INSTRUCTIONS.keep(asked.instructions);
    }
    citing.hide();
    choose(asked.style);
    const writing = writeDigest(itemId, documentId, asked, model);
    setWritings((before) => new Map(before).set(asked.style, writing));
    follow(asked.style, writing.end);
    if (current && asked.style === FLASH) {
      tellFlashBegun(itemId);
      writing.end.then(tellFlashesChanged);
    }
  }

  const lastChosen = KEPT_STYLE.read();
  const latest = [...kept.values()].sort(
    (one, other) => Date.parse(other.written) - Date.parse(one.written),
  )[0];
  // The styles that have something to show: a digest kept, or a writing under way or failed.
  const present = styles
    .map((offered) => offered.id)
    .filter((style) => kept.has(style) || writings.has(style));
  const shown =
    picked ?? present.find((style) => style === lastChosen) ?? latest?.style ?? present[0];
  const offer = styles.find((style) => style.id === shown);

  if (offer === undefined) {
    return (
      <>
        {flashUnreadLine}
        <div className="digest-offers">
          <p className="lead">{say(NO_DIGEST)}</p>
          <ul>
            {styles.map((style) => (
              <li key={style.id}>
                <button
                  onClick={() =>
                    style.id === CUSTOM ? choose(style.id) : write({ style: style.id })
                  }
                >
                  <span className="name">{say(style.name)}</span>
                  <span className="description">{say(style.description)}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      </>
    );
  }
  const digest = kept.get(offer.id);
  const busy = writings.get(offer.id)?.state === "writing";
  const inRow = styles.filter((style) => style === offer || present.includes(style.id));
  const others = styles.filter((style) => !inRow.includes(style));
  return (
    <>
      <div className="digest-bar">
        <div className="digest-styles" role="group" aria-label={say(STYLES)}>
          {oneColumn && (
            <StyleMenu styles={styles} onChoose={choose} current={{ offer, kept, writings }} />
          )}
          {!oneColumn &&
            inRow.map((style) => (
              <button
                key={style.id}
                className="chip"
                aria-pressed={style === offer}
                data-writing={writings.get(style.id)?.state === "writing"}
                title={
                  kept.has(style.id)
                    ? say(WRITTEN)(say(style.description))
                    : say(style.description)
                }
                onClick={() => choose(style.id)}
              >
                {say(style.name)}
              </button>
            ))}
          {!oneColumn && others.length > 0 && <StyleMenu styles={others} onChoose={choose} />}
        </div>
        {digest !== undefined && (
          <button
            className={oneColumn ? "rewrite quiet" : "icon"}
            aria-label={oneColumn ? undefined : say(WRITE_AGAIN)}
            aria-disabled={busy}
            title={say(WRITE_AGAIN)}
            onClick={() =>
              !busy &&
              write(
                offer.id === CUSTOM
                  ? { style: CUSTOM, instructions: digest.instructions ?? "" }
                  : { style: offer.id },
              )
            }
          >
            <Sign of="again" />
            {oneColumn && say(REWRITE)}
          </button>
        )}
      </div>
      {flashUnreadLine}
      <StylePane
        key={offer.id}
        itemId={itemId}
        offer={offer}
        digest={digest}
        writing={writings.get(offer.id)}
        draft={draft}
        citing={citing}
        onWrite={write}
        onDraft={setDraft}
      />
    </>
  );
}

const FIND_WORKS: Words = { zh: "识别 PDF 中的独立篇目", en: "Identify independent works in this PDF" };
const SINGLE_WORK: Words = { zh: "按一篇作品阅读", en: "Read as one work" };
const OPEN_WORK: Words = { zh: "查看篇目原文", en: "Open the work in the source" };
const EVIDENCE: Words = { zh: "查看识别依据", en: "Show identifying passage" };
const DIGEST_WORK: Words = { zh: "生成本篇摘要", en: "Write a digest of this work" };
const WORKS: Words = { zh: "合集篇目", en: "Works in this collection" };
const WHOLE_PDF: Words = { zh: "整份 PDF 的摘要", en: "Whole PDF digest" };
const WORKING: Words = { zh: "处理中…", en: "Working…" };
const PAGES: Words<(first: number, last: number) => string> = {
  zh: (first, last) => `第 ${first}–${last} 页`,
  en: (first, last) => `pp. ${first}–${last}`,
};

type WorkPanelProps = { itemId: string; documentId: string; model: string | undefined; citing: Citing };

function OneWork({ itemId, documentId, model, citing, work }: WorkPanelProps & {
  work: Collection["works"][number];
}) {
  const say = useWords();
  const appearing = useComingIn(NUMBERS_APPEARING);
  const loaded = useLoaded(() => readWorkDigest(documentId, work.first), documentId);
  const [written, setWritten] = useState<WorkDigest>();
  const [writing, setWriting] = useState(() => pendingWorkDigest(documentId, work.first));
  const [failure, setFailure] = useState<string>();
  const digest = written ?? (loaded.state === "ready" ? loaded.value : null);
  useEffect(() => {
    if (!writing) return;
    writing.then(setWritten, (error: unknown) => setFailure(reasonOf(error)))
      .finally(() => setWriting(undefined));
  }, [writing]);
  function write() {
    setFailure(undefined);
    setWriting(writeWorkDigest(documentId, work.first, model));
  }
  return (
    <section>
      <button onClick={() => citing.point([work.opening], "pages")}>{say(OPEN_WORK)}</button>
      {work.first_page != null && work.last_page != null && (
        <span> {say(PAGES)(work.first_page + 1, work.last_page + 1)}</span>
      )}
      <button onClick={() => citing.point([work.evidence])}>{say(EVIDENCE)}</button>
      <button disabled={!!writing || loaded.state === "loading"} onClick={write}>
        {say(writing ? WORKING : digest ? WRITE_AGAIN : DIGEST_WORK)}
      </button>
      {(failure || loaded.state === "failed") && <p className="status failed">
        {failure ?? (loaded.state === "failed" ? loaded.reason : "")}
      </p>}
      {digest && <DigestBody itemId={itemId} digest={digest} citing={citing} appearing={appearing} />}
    </section>
  );
}

function PdfWorks({ children, current, ...props }: WorkPanelProps & {
  children: (assess: (() => void) | undefined) => ReactNode;
  current: boolean;
}) {
  const { documentId, model } = props;
  const say = useWords();
  const loaded = useLoaded(() => readCollection(documentId), documentId);
  const [assessed, setAssessed] = useState<Collection>();
  const [start, setStart] = useState<number>();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string>();
  const collection = assessed ?? (loaded.state === "ready" ? loaded.value : null);
  const work = collection?.works.find((entry) => entry.first === start) ?? collection?.works[0];
  function assess() {
    if (collection || busy) {
      return;
    }
    setBusy(true);
    setFailure(undefined);
    assessCollection(documentId, model)
      .then(setAssessed, (error: unknown) => setFailure(reasonOf(error)))
      .finally(() => setBusy(false));
  }
  return (
    <>
      <section className="pdf-works">
        {collection == null ? (
          <button disabled={busy || loaded.state === "loading"} onClick={assess}>
            {say(busy ? WORKING : FIND_WORKS)}
          </button>
        ) : work ? (
          <>
            <label>
              {say(WORKS)}
              <select value={work.first} onChange={(event) => setStart(Number(event.target.value))}>
                {collection.works.map((entry) => (
                  <option key={entry.first} value={entry.first}>{entry.title}</option>
                ))}
              </select>
            </label>
            <OneWork key={work.first} {...props} work={work} />
          </>
        ) : (
          <p>{say(SINGLE_WORK)}</p>
        )}
        {(failure || loaded.state === "failed") && (
          <p className="status failed">{failure ?? (loaded.state === "failed" && loaded.reason)}</p>
        )}
        {work && <h2>{say(WHOLE_PDF)}</h2>}
      </section>
      {children(current ? assess : undefined)}
    </>
  );
}

// What infonium wrote about the open item, in the styles the reader chose. Its citations point
// into the reader, at passages of the document that is on show there. A digest is written by
// the model chosen when the reader asks for it; one that is kept stays when another model is
// chosen.
export function DigestPanel({
  pdf,
  documentId,
  current,
  itemId,
  model,
  citing,
}: {
  pdf: boolean;
  documentId: string;
  current: boolean;
  itemId: string;
  model: string | undefined;
  citing: Citing;
}) {
  const say = useWords();
  // The item's writings, under way or failed, are taken before the digests kept are read: one
  // that ends while they are read is then still followed, though the digests read may not hold
  // its digest.
  const loaded = useLoaded(() => {
    const writings = digestWritings(documentId);
    return Promise.all([offeredStyles(), readDigests(itemId, documentId)]).then(([styles, kept]) => ({
      styles,
      kept,
      writings,
    }));
  }, documentId);
  const content = (onWrite?: () => void) => (
    <>
      {loaded.state === "loading" && <p className="status">{say(READING_DIGESTS)}</p>}
      {loaded.state === "failed" && (
        <p className="status failed">
          {say(DIGESTS_UNREAD)}
          {loaded.reason}
        </p>
      )}
      {loaded.state === "ready" && (
        <Digests
          onWrite={onWrite}
          documentId={documentId}
          current={current}
          itemId={itemId}
          model={model}
          citing={citing}
          styles={loaded.value.styles}
          keptAtFirst={loaded.value.kept}
          writingsAtFirst={loaded.value.writings}
        />
      )}
    </>
  );
  return (
    <div className="digest">
      {pdf ? (
        <PdfWorks
          itemId={itemId}
          documentId={documentId}
          current={current}
          model={model}
          citing={citing}
        >
          {content}
        </PdfWorks>
      ) : content()}
    </div>
  );
}
