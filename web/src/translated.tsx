import {
  createContext,
  Fragment,
  memo,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { BlockForm, MarkedText, SourceBlock } from "./blocks";
import type { Anchor, Block, Segment, TranslatedBlock } from "./client";
import { CANCEL, TRY_AGAIN } from "./commonwords";
import { TRANSLATION_ARRIVING, useComingIn } from "./comingin";
import { RisenQuestion } from "./menu";
import type { Setting } from "./setting";
import { Figure } from "./statusline";
import { ToSettings } from "./tosettings";
import type { Again, TranslationState } from "./translation";
import { useOneColumn } from "./windowwidth";
import { FORMAT_LANGUAGES, useWords, type Say, type Words } from "./words";
import "./translated.css";

// The element that holds a block's translation carries the block's number in this attribute,
// never in the one a source block carries, so that nothing takes one for the other.
export const TRANSLATION_ATTRIBUTE = "data-translation";
export const POINTED_CLASS = "pointed";
export const SEGMENT_CLASS = "segment";
// Segments of one block follow each other as sentences of one paragraph do.
export const SEGMENT_GAP = " ";
// The control to translate a block again stands in the narrow margin beside the block, where
// a word would not fit. Its mark is drawn by its stylesheet from this attribute, not written
// into the page, so that a selection that runs past it copies nothing of it.
const AGAIN_MARK = "↻";
export const MARK_ATTRIBUTE = "data-mark";
const TRANSLATED_CLASS = "translated";
const BESIDE_CLASS = "beside";

const MISSING_HINT: Words = {
  zh: "这一段没能译出，用摘要和对话的模型单独翻译这一段",
  en: "This paragraph was not translated. Translate it on its own with the model for digests and chat",
};
const AGAIN_HINT: Words = {
  zh: "用摘要和对话的模型重新翻译这一段",
  en: "Translate this paragraph again with the model for digests and chat",
};
const MISSING_LABEL: Words = { zh: "单独翻译这一段", en: "Translate this paragraph on its own" };
const AGAIN_LABEL: Words = { zh: "重新翻译这一段", en: "Translate this paragraph again" };
const MISSING_UNDERWAY: Words = {
  zh: "正在单独翻译这一段…",
  en: "Translating this paragraph on its own…",
};
const AGAIN_UNDERWAY: Words = { zh: "正在重新翻译这一段…", en: "Translating this paragraph again…" };
const AGAIN_FAILED: Words = { zh: "重新翻译没有成功：", en: "Translating again failed: " };

// Where a translation stopped, as the status line tells it.
type Stop = { model: string; total: number; translated: number; left: number };
const STOPPED: Words<(stop: Stop) => ReactNode> = {
  zh: ({ model, total, translated, left }) => (
    <>
      用 {model} 的翻译停在了半路：<Figure>{total}</Figure> 段中已译{" "}
      <Figure>{translated}</Figure> 段，其余 <Figure>{left}</Figure>{" "}
      段先显示原文。在「文本」里，没译的段落旁有 ↻，可以单独翻译它。
    </>
  ),
  en: ({ model, total, translated, left }) => (
    <>
      The translation with {model} stopped halfway: <Figure>{translated}</Figure> of{" "}
      <Figure>{total}</Figure> {total === 1 ? "paragraph" : "paragraphs"} translated,{" "}
      <Figure>{left}</Figure> left in the source for now. In “Text”, ↻ beside a paragraph not
      translated translates it on its own.
    </>
  ),
};
const GO_ON: Words = { zh: "继续翻译", en: "Go on translating" };
const GO_ON_WITH: Words<(model: string) => string> = {
  zh: (model) => `改用 ${model} 继续翻译`,
  en: (model) => `Go on translating with ${model}`,
};
const REASON: Words = { zh: "原因：", en: "Reason: " };
// What stands between the names of the models that made a translation.
const MODELS_GAP: Words = { zh: "、", en: ", " };
// What a finished translation cost, in tokens counted in the interface language's way.
const COST: Words<(input: string, output: string) => ReactNode> = {
  zh: (input, output) => (
    <>
      输入 <Figure>{input}</Figure> · 输出{" "}
      <Figure>{output}</Figure> tokens
    </>
  ),
  en: (input, output) => (
    <>
      in <Figure>{input}</Figure> · out <Figure>{output}</Figure> tokens
    </>
  ),
};
const LOADING: Words = { zh: "正在读取译文…", en: "Reading the translation…" };
const UNLOADED: Words = { zh: "译文取不到：", en: "The translation could not be read: " };
const RECONNECTING: Words = {
  zh: "与服务的连接断了，正在重连…",
  en: "The connection to the service was lost. Reconnecting…",
};
const AWAITING_FIRST: Words<(model: string) => ReactNode> = {
  zh: (model) => <>正在用 {model} 翻译，第一批译文还没有到，通常要等几十秒</>,
  en: (model) => (
    <>Translating with {model}. The first paragraphs usually take some tens of seconds.</>
  ),
};
const TRANSLATING: Words<(model: string, translated: number, total: number) => ReactNode> = {
  zh: (model, translated, total) => (
    <>
      正在用 {model} 翻译：已译 <Figure>{translated}</Figure> /{" "}
      <Figure>{total}</Figure> 段
    </>
  ),
  en: (model, translated, total) => (
    <>
      Translating with {model}: <Figure>{translated}</Figure> / <Figure>{total}</Figure>{" "}
      {total === 1 ? "paragraph" : "paragraphs"}
    </>
  ),
};
const UNNEEDED: Words<(language: string) => ReactNode> = {
  zh: (language) => <>原文已是{language}，不用翻译，下面是原文。</>,
  en: (language) => (
    <>The source is already in {language} and needs no translation; below is the source.</>
  ),
};
const ANYWAY: Words = { zh: "仍然翻译", en: "Translate anyway" };
const FINISHED: Words<(models: string) => ReactNode> = {
  zh: (models) => <>已译完 · {models}</>,
  en: (models) => <>Translated · {models}</>,
};
const ANEW: Words = { zh: "全部重新翻译", en: "Translate all again" };
const ASKING_ANEW: Words = { zh: "确认全部重新翻译", en: "Confirm translating all again" };
// What translating all again loses, and with which model it is to be done, if one is chosen.
const LOST_ANEW: Words<(model: string | undefined, kept: number) => ReactNode> = {
  zh: (model, kept) => (
    <>
      {model === undefined ? "" : `用 ${model} `}重新翻译会丢掉现有的{" "}
      <Figure>{kept}</Figure> 段译文，要等新的译文从头译出。
    </>
  ),
  en: (model, kept) => (
    <>
      Translating again{model === undefined ? "" : ` with ${model}`} discards the{" "}
      <Figure>{kept}</Figure> {kept === 1 ? "paragraph" : "paragraphs"} translated so far, and
      the new translation starts from the beginning.
    </>
  ),
};
const DISCARD: Words = { zh: "丢掉并重新翻译", en: "Discard and translate again" };

// Whether the reader is watching the text a block's translation comes into: the view stands on
// show, having arrived (reader.tsx keeps it). A translation that comes in while it is watched,
// as a setting shows it or as it arrives, fades in where it stands; one that comes with its
// view, as the view opens or comes back, comes in with the view's own fade, and would come in
// after the text if it faded as well.
export const Watched = createContext<RefObject<boolean>>({ current: false });

// The tag of the language the translation on show is in, which every element that holds a
// translation says it is in, for the browser's choice of glyphs, hyphenation and voice.
export const TranslationLanguage = createContext<string | undefined>(undefined);

// A range of a block's text, in code points.
export type TextRange = { start: number; end: number };

export function overlaps(first: TextRange, second: TextRange): boolean {
  return first.start < second.end && second.start < first.end;
}

function SegmentText({ segment, pointed }: { segment: Segment; pointed: boolean }) {
  return (
    <span className={pointed ? `${SEGMENT_CLASS} ${POINTED_CLASS}` : SEGMENT_CLASS}>
      <MarkedText text={segment.text} marks={segment.marks} />
    </span>
  );
}

// A control to translate one block again, and what has come of doing so. It stands in the
// margin beside the block, clear of its words; where there is a pointer that hovers it shows
// on hover and on focus, and elsewhere it is always on show.
export function AgainControl({
  number,
  again,
  onAgain,
  missing = false,
}: {
  number: number;
  again: Again | undefined;
  onAgain: (blockNumber: number) => void;
  missing?: boolean;
}) {
  const say = useWords();
  return (
    <>
      <button
        className="again"
        disabled={again?.state === "underway"}
        title={say(missing ? MISSING_HINT : AGAIN_HINT)}
        aria-label={say(missing ? MISSING_LABEL : AGAIN_LABEL)}
        onClick={() => onAgain(number)}
        {...{ [MARK_ATTRIBUTE]: AGAIN_MARK }}
      />
      {again?.state === "underway" && (
        <p className="again-note">{say(missing ? MISSING_UNDERWAY : AGAIN_UNDERWAY)}</p>
      )}
      {again?.state === "failed" && (
        <p className="again-note failed">
          {say(AGAIN_FAILED)}
          {again.reason}
          <ToSettings reason={again.reason} />
        </p>
      )}
    </>
  );
}

function TranslationOf({
  block,
  documentId,
  number,
  translated,
  beside,
  again,
  pointed,
  onAgain,
}: {
  block: Block;
  documentId: string;
  number: number;
  translated: TranslatedBlock;
  beside: boolean;
  again: Again | undefined;
  pointed: Anchor | undefined;
  onAgain: (blockNumber: number) => void;
}) {
  // A block's translation is first drawn as it comes in, as it arrives or as a setting shows
  // it, and fades in then if its text is watched.
  const watched = useContext(Watched);
  const lang = useContext(TranslationLanguage);
  const arriving = useComingIn(TRANSLATION_ARRIVING);
  useLayoutEffect(() => {
    if (watched.current) {
      arriving.begin();
    }
  }, []);
  const isPointed = (segment: Segment) => pointed !== undefined && overlaps(segment, pointed);
  const content = translated.segments.map((segment, index) => (
    <Fragment key={index}>
      {index > 0 && SEGMENT_GAP}
      <SegmentText segment={segment} pointed={isPointed(segment)} />
    </Fragment>
  ));
  // A table's cells hold no element of their own around each segment, so a table is marked
  // whole.
  const tablePointed = block.kind === "table" && translated.segments.some(isPointed);
  return (
    <div
      ref={arriving.carrier}
      className={[TRANSLATED_CLASS, beside && BESIDE_CLASS, arriving.className]
        .filter(Boolean)
        .join(" ")}
      lang={lang}
      {...{ [TRANSLATION_ATTRIBUTE]: number }}
    >
      <BlockForm
        block={block}
        documentId={documentId}
        text={translated.segments.map((segment) => segment.text).join(SEGMENT_GAP)}
        content={content}
        marking={tablePointed ? { className: POINTED_CLASS } : {}}
      />
      <AgainControl number={number} again={again} onAgain={onAgain} />
    </div>
  );
}

// One block of the text as the setting asks for it: its source, its translation, or the one
// followed by the other. A block without a translation is shown as its source. The source
// stays in the page when only the translation is on show, so that a citation of it can be
// resolved there. Rows are drawn again only when what they are given changes, so a
// translation that arrives in pieces redraws only the blocks of each piece.
export const Row = memo(function Row({
  block,
  documentId,
  number,
  setting,
  translated,
  again,
  pointed,
  onAgain,
  missing,
}: {
  block: Block;
  documentId: string;
  number: number;
  setting: Setting;
  translated: TranslatedBlock | undefined;
  again: Again | undefined;
  pointed: Anchor | undefined;
  onAgain: (blockNumber: number) => void;
  // Whether the block is left in its source by a translation that stopped, though it is one to
  // translate: it can then be translated by itself.
  missing: boolean;
}) {
  if (setting !== "source" && translated === undefined && missing) {
    return (
      <div className="untranslated">
        <SourceBlock block={block} documentId={documentId} number={number} hidden={false} />
        <AgainControl number={number} again={again} onAgain={onAgain} missing />
      </div>
    );
  }
  if (setting === "source" || translated === undefined) {
    return <SourceBlock block={block} documentId={documentId} number={number} hidden={false} />;
  }
  return (
    <>
      <SourceBlock
        block={block}
        documentId={documentId}
        number={number}
        hidden={setting === "translation"}
      />
      <TranslationOf
        block={block}
        documentId={documentId}
        number={number}
        translated={translated}
        beside={setting === "both"}
        again={again}
        // Beside its source, a passage pointed at is highlighted in the source alone.
        pointed={setting === "translation" ? pointed : undefined}
        onAgain={onAgain}
      />
    </>
  );
});

// A stop is said from the counts the service gives, with where a block left out can be
// translated by itself; why it stopped follows as the service puts it, a detail read as it
// stands. A translation goes on with the model chosen now, which the control names when it is
// not the one the translation stopped with.
function StoppedNote({
  progress,
  model,
  onGoOn,
}: {
  progress: { model: string; translated: number; total: number; reason: string };
  model: string | undefined;
  onGoOn: () => void;
}) {
  const say = useWords();
  const left = progress.total - progress.translated;
  const changed = model !== undefined && model !== progress.model;
  return (
    <p className="translation-note failed">
      <span>
        {say(STOPPED)({
          model: progress.model,
          total: progress.total,
          translated: progress.translated,
          left,
        })}
      </span>
      <button className="bare" onClick={onGoOn}>
        {changed ? say(GO_ON_WITH)(model) : say(GO_ON)}
      </button>
      <span className="stopped-reason">
        {say(REASON)}
        {progress.reason}
      </span>
      <ToSettings reason={progress.reason} />
    </p>
  );
}

// The models that made the blocks on show, a translation's own and the one that translates a
// block again, in the order they first come.
function modelsOf(blocks: ReadonlyMap<number, TranslatedBlock>, say: Say): string {
  return [...new Set(Array.from(blocks.values(), (block) => block.model))].join(say(MODELS_GAP));
}

// What the translation on show cost, once it is finished.
export function translationCost({ loaded }: TranslationState, say: Say): ReactNode {
  if (loaded?.state !== "ready" || loaded.value.progress.kind !== "translated") {
    return undefined;
  }
  const counted = (tokens: number) => tokens.toLocaleString(say(FORMAT_LANGUAGES));
  return say(COST)(counted(loaded.value.input_tokens), counted(loaded.value.output_tokens));
}

// How far the translation has come, and what can be done about it from there, in the status line.
// A line that is narrow, as on a phone, leaves out what a finished one cost, which the settings
// tell (display.tsx), and cuts the names of the models that made it.
export function TranslationNote({ translation }: { translation: TranslationState }) {
  const say = useWords();
  const loaded = translation.loaded;
  if (loaded === undefined) {
    return null;
  }
  if (loaded.state === "loading") {
    return <p className="translation-note">{say(LOADING)}</p>;
  }
  if (loaded.state === "failed") {
    return (
      <p className="translation-note failed">
        {say(UNLOADED)}
        {loaded.reason}
        <ToSettings reason={loaded.reason} />
        <button className="bare" onClick={translation.readAgain}>
          {say(TRY_AGAIN)}
        </button>
      </p>
    );
  }
  const { progress, language } = loaded.value;
  const languageName = say(language.interface_names);
  const interrupted = translation.interrupted && (
    <span className="interrupted">{say(RECONNECTING)}</span>
  );
  switch (progress.kind) {
    case "unasked": {
      const model = translation.model;
      return (
        <p className="translation-note">
          {say({
            zh: `还没有${languageName}的译文。`,
            en: `No translation into ${languageName} yet.`,
          })}
          <button className="bare" onClick={translation.goOn}>
            {model === undefined
              ? say({ zh: "翻译", en: "Translate" })
              : say({ zh: `用 ${model} 翻译`, en: `Translate with ${model}` })}
          </button>
          {interrupted}
        </p>
      );
    }
    case "translating":
      // The first blocks come only after some tens of seconds, for a translation that first
      // reads the document through and for one that goes on alike; until then there is
      // nothing to count.
      return progress.translated === 0 ? (
        <p className="translation-note">
          <span>{say(AWAITING_FIRST)(progress.model)}</span>
          <progress />
          {interrupted}
        </p>
      ) : (
        <p className="translation-note">
          <span>{say(TRANSLATING)(progress.model, progress.translated, progress.total)}</span>
          <progress value={progress.translated} max={Math.max(progress.total, 1)} />
          {interrupted}
        </p>
      );
    case "stopped":
      return (
        <StoppedNote progress={progress} model={translation.model} onGoOn={translation.goOn} />
      );
    case "unneeded":
      // The service judges the language from a sample; a reader who finds passages in another
      // language may have the document translated all the same.
      return (
        <p className="translation-note">
          {say(UNNEEDED)(languageName)}
          <button className="bare" onClick={translation.anew}>
            {say(ANYWAY)}
          </button>
        </p>
      );
    case "translated": {
      const models = modelsOf(translation.blocks, say);
      return (
        <p className="translation-note finished">
          <span className="made-by" title={models}>
            {say(FINISHED)(models)}
            <span className="cost"> · {translationCost(translation, say)}</span>
          </span>
          <AnewControl translation={translation} kept={translation.blocks.size} />
        </p>
      );
    }
  }
}

// Translating anew throws away every block translated so far, so it is asked for twice: the
// first press says what is lost, and only the second translates anew. The question takes the
// keyboard, and given up, hands it back to the press that asked. In one column it is asked in an
// action sheet over the press, where the press that throws the translation away is one that
// destroys.
function AnewControl({ translation, kept }: { translation: TranslationState; kept: number }) {
  const say = useWords();
  const [asking, setAsking] = useState<"not yet" | "now" | "given up">("not yet");
  const anewButton = useRef<HTMLButtonElement>(null);
  const oneColumn = useOneColumn();
  const giveUp = () => setAsking("given up");
  if (asking !== "now" || oneColumn) {
    return (
      <>
        <button
          ref={anewButton}
          className="bare"
          autoFocus={asking === "given up"}
          onClick={() => setAsking("now")}
        >
          {say(ANEW)}
        </button>
        {asking === "now" && (
          <RisenQuestion
            opener={anewButton}
            label={say(ASKING_ANEW)}
            onLeave={(refocus) => {
              giveUp();
              if (refocus) {
                anewButton.current?.focus();
              }
            }}
          >
            <p>{say(LOST_ANEW)(translation.model, kept)}</p>
            <div className="choices">
              <button
                className="danger"
                onClick={() => {
                  giveUp();
                  anewButton.current?.focus();
                  translation.anew();
                }}
              >
                {say(DISCARD)}
              </button>
            </div>
          </RisenQuestion>
        )}
      </>
    );
  }
  return (
    <span
      className="anew-asking"
      role="group"
      aria-label={say(ASKING_ANEW)}
      onKeyDown={(event) => event.key === "Escape" && giveUp()}
    >
      <span>{say(LOST_ANEW)(translation.model, kept)}</span>
      <button
        className="primary"
        onClick={() => {
          giveUp();
          translation.anew();
        }}
      >
        {say(DISCARD)}
      </button>
      <button className="quiet" autoFocus onClick={giveUp}>
        {say(CANCEL)}
      </button>
    </span>
  );
}
