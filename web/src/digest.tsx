import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  digestWritings,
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
import { useEntrance, type Entrance } from "./entrance";
import {
  Citations,
  citationNumbers,
  LostCitations,
  NUMBERS_APPEARING,
  type CitationNumbers,
  type Citing,
} from "./citing";
import { useLoaded } from "./loading";
import { MenuItem, Popup, useToggled } from "./menu";
import { NOTE_GUTTER, NoteDown, statementTaking } from "./notedown";
import { Sign } from "./sign";
import { boldPieces, StatementWords } from "./statementwords";
import "./digest.css";

const CUSTOM = "custom" satisfies DigestStyle;
// The most characters a custom style's instructions may have, as the service holds them to.
const CUSTOM_INSTRUCTIONS_CHARACTERS = 2000;
const SAID_SOMETHING = /\S/;
// What the reader chose last, kept with the browser as the models chosen are: the style on
// show, and the instructions of the custom style last written.
const STYLE_KEY = "infonium.digestStyle";
const INSTRUCTIONS_KEY = "infonium.customInstructions";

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
          label="记到笔记：这句摘要"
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
  digest: Digest;
  citing: Citing;
  appearing: Entrance;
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
      <footer className="spent">
        {digest.model} · 输入 {digest.input_tokens.toLocaleString()} · 输出{" "}
        {digest.output_tokens.toLocaleString()} tokens
      </footer>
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
  const count = characterCount(text);
  const over = count > CUSTOM_INSTRUCTIONS_CHARACTERS;
  return (
    <div className="instructions-box">
      <textarea
        aria-label="自定义摘要的要求"
        placeholder="例如：按时间顺序列出文中的事件，每条以日期开头"
        value={text}
        rows={4}
        onChange={(event) => onChange(event.target.value)}
      />
      <div className="instructions-foot">
        <span className={over ? "count over" : "count"} aria-live="polite">
          {count.toLocaleString()} / {CUSTOM_INSTRUCTIONS_CHARACTERS.toLocaleString()}
        </span>
        {onCancel !== undefined && (
          <button className="quiet" onClick={onCancel}>
            取消
          </button>
        )}
        <button
          className="write primary"
          disabled={disabled || over || !SAID_SOMETHING.test(text)}
          onClick={() => onWrite(text)}
        >
          生成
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
      <span className="label">按这些要求生成：</span>
      <p>{instructions}</p>
      <button
        className="quiet"
        disabled={disabled}
        onClick={() => onDraft(failedInstructions ?? instructions)}
      >
        修改要求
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
  const appearing = useEntrance(NUMBERS_APPEARING);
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
      {writing?.state === "failed" && <p className="status failed">生成失败：{writing.reason}</p>}
      {busy ? (
        <p className="status">正在生成「{offer.name}」摘要…</p>
      ) : digest === undefined ? (
        <div className="unwritten">
          <p className="description">{offer.description}</p>
          {style === CUSTOM ? (
            <InstructionsBox
              text={draft ?? failedInstructions ?? localStorage.getItem(INSTRUCTIONS_KEY) ?? ""}
              disabled={busy}
              onChange={onDraft}
              onWrite={writeDraft}
              onCancel={undefined}
            />
          ) : (
            <button className="write" onClick={() => onWrite({ style })}>
              生成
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

// The styles that are not in the row, behind a press at its end: each a name over what its digest
// holds. Choosing one puts it on show and writes nothing.
function MoreStyles({
  styles,
  onChoose,
}: {
  styles: StyleOffer[];
  onChoose: (style: DigestStyle) => void;
}) {
  const { control, opening, leave } = useToggled("left");
  return (
    <>
      <button className="more-styles chip" aria-haspopup="menu" {...control}>
        ＋ 风格
      </button>
      {opening !== undefined && (
        <Popup opening={opening} role="menu" label="其他风格" onLeave={leave}>
          <p className="menu-heading" aria-hidden="true">
            其他风格
          </p>
          {styles.map((style) => (
            <MenuItem
              key={style.id}
              onChoose={() => {
                leave(true);
                // With the last of these styles in the row the press goes, and the keyboard to the
                // first of the row.
                if (styles.length === 1) {
                  opening.opener.parentElement?.querySelector("button")?.focus();
                }
                onChoose(style.id);
              }}
            >
              <span className="style-offer">
                <span className="name">{style.name}</span>
                <span className="description">{style.description}</span>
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
  itemId,
  model,
  citing,
  styles,
  keptAtFirst,
  writingsAtFirst,
}: {
  itemId: string;
  model: string | undefined;
  citing: Citing;
  styles: StyleOffer[];
  keptAtFirst: Digest[];
  writingsAtFirst: ReadonlyMap<DigestStyle, DigestWriting>;
}) {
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

  function choose(style: DigestStyle) {
    localStorage.setItem(STYLE_KEY, style);
    setPicked(style);
  }

  // The chips of the digest that is written anew are gone, so the passage one of them showed
  // is taken off show with them.
  function write(asked: ChosenStyle) {
    if (asked.style === CUSTOM) {
      localStorage.setItem(INSTRUCTIONS_KEY, asked.instructions);
    }
    citing.hide();
    choose(asked.style);
    const writing = writeDigest(itemId, asked, model);
    setWritings((before) => new Map(before).set(asked.style, writing));
    follow(asked.style, writing.end);
  }

  const lastChosen = localStorage.getItem(STYLE_KEY);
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
      <div className="digest-offers">
        <p className="lead">还没有摘要。选一种风格生成：</p>
        <ul>
          {styles.map((style) => (
            <li key={style.id}>
              <button
                onClick={() =>
                  style.id === CUSTOM ? choose(style.id) : write({ style: style.id })
                }
              >
                <span className="name">{style.name}</span>
                <span className="description">{style.description}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    );
  }
  const digest = kept.get(offer.id);
  const busy = writings.get(offer.id)?.state === "writing";
  const inRow = styles.filter((style) => style === offer || present.includes(style.id));
  const others = styles.filter((style) => !inRow.includes(style));
  return (
    <>
      <div className="digest-bar">
        <div className="digest-styles" role="group" aria-label="摘要风格">
          {inRow.map((style) => (
            <button
              key={style.id}
              className="chip"
              aria-pressed={style === offer}
              data-writing={writings.get(style.id)?.state === "writing"}
              title={kept.has(style.id) ? `${style.description}（已生成）` : style.description}
              onClick={() => choose(style.id)}
            >
              {style.name}
            </button>
          ))}
          {others.length > 0 && <MoreStyles styles={others} onChoose={choose} />}
        </div>
        {digest !== undefined && (
          <button
            className="icon"
            aria-label="重新生成"
            aria-disabled={busy}
            title="重新生成"
            onClick={() =>
              !busy &&
              write(
                offer.id === CUSTOM
                  ? { style: CUSTOM, instructions: digest.instructions ?? "" }
                  : { style: offer.id },
              )
            }
          >
            <Sign name="again" />
          </button>
        )}
      </div>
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

// What infonium wrote about the open item, in the styles the reader chose. Its citations point
// into the reader, at passages of the document that is on show there. A digest is written by
// the model chosen when the reader asks for it; one that is kept stays when another model is
// chosen.
export function DigestPanel({
  itemId,
  model,
  citing,
}: {
  itemId: string;
  model: string | undefined;
  citing: Citing;
}) {
  // The item's writings, under way or failed, are taken before the digests kept are read: one
  // that ends while they are read is then still followed, though the digests read may not hold
  // its digest.
  const loaded = useLoaded(() => {
    const writings = digestWritings(itemId);
    return Promise.all([offeredStyles(), readDigests(itemId)]).then(([styles, kept]) => ({
      styles,
      kept,
      writings,
    }));
  }, itemId);
  return (
    <div className="digest">
      {loaded.state === "loading" && <p className="status">正在读取摘要…</p>}
      {loaded.state === "failed" && <p className="status failed">读不到摘要：{loaded.reason}</p>}
      {loaded.state === "ready" && (
        <Digests
          itemId={itemId}
          model={model}
          citing={citing}
          styles={loaded.value.styles}
          keptAtFirst={loaded.value.kept}
          writingsAtFirst={loaded.value.writings}
        />
      )}
    </div>
  );
}
