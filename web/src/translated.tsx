import {
  createContext,
  Fragment,
  memo,
  useContext,
  useLayoutEffect,
  useState,
  type ReactNode,
  type RefObject,
} from "react";
import { BlockForm, MarkedText, SourceBlock } from "./blocks";
import type { Anchor, Block, Segment, TranslatedBlock } from "./client";
import { TRANSLATION_ARRIVING, useEntrance } from "./entrance";
import type { Setting } from "./setting";
import { Figure } from "./statusline";
import type { Again, TranslationState } from "./translation";
import { useWords } from "./words";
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
  return (
    <>
      <button
        className="again"
        disabled={again?.state === "underway"}
        title={
          missing
            ? "这一段没能译出，用摘要和对话的模型单独翻译这一段"
            : "用摘要和对话的模型重新翻译这一段"
        }
        aria-label={missing ? "单独翻译这一段" : "重新翻译这一段"}
        onClick={() => onAgain(number)}
        {...{ [MARK_ATTRIBUTE]: AGAIN_MARK }}
      />
      {again?.state === "underway" && (
        <p className="again-note">{missing ? "正在单独翻译这一段…" : "正在重新翻译这一段…"}</p>
      )}
      {again?.state === "failed" && (
        <p className="again-note failed">重新翻译没有成功：{again.reason}</p>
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
  const arriving = useEntrance(TRANSLATION_ARRIVING);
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
  const left = progress.total - progress.translated;
  const changed = model !== undefined && model !== progress.model;
  return (
    <p className="translation-note failed">
      <span>
        用 {progress.model} 的翻译停在了半路：<Figure>{progress.total}</Figure> 段中已译{" "}
        <Figure>{progress.translated}</Figure> 段，其余 <Figure>{left}</Figure>{" "}
        段先显示原文。在「文本」里，没译的段落旁有 ↻，可以单独翻译它。
      </span>
      <button className="bare" onClick={onGoOn}>
        {changed ? `改用 ${model} 继续翻译` : "继续翻译"}
      </button>
      <span className="stopped-reason">原因：{progress.reason}</span>
    </p>
  );
}

// The models that made the blocks on show, a translation's own and the one that translates a
// block again, in the order they first come.
function modelsOf(blocks: ReadonlyMap<number, TranslatedBlock>): string {
  return [...new Set(Array.from(blocks.values(), (block) => block.model))].join("、");
}

// What the translation on show cost, once it is finished.
export function translationCost({ loaded }: TranslationState): ReactNode {
  return loaded?.state === "ready" && loaded.value.progress.kind === "translated" ? (
    <>
      输入 <Figure>{loaded.value.input_tokens.toLocaleString()}</Figure> · 输出{" "}
      <Figure>{loaded.value.output_tokens.toLocaleString()}</Figure> tokens
    </>
  ) : undefined;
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
    return <p className="translation-note">正在读取译文…</p>;
  }
  if (loaded.state === "failed") {
    return (
      <p className="translation-note failed">
        译文取不到：{loaded.reason}
        <button className="bare" onClick={translation.readAgain}>
          再试一次
        </button>
      </p>
    );
  }
  const { progress, language } = loaded.value;
  const languageName = say(language.interface_names);
  const interrupted = translation.interrupted && (
    <span className="interrupted">与服务的连接断了，正在重连…</span>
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
          <span>正在用 {progress.model} 翻译，第一批译文还没有到，通常要等几十秒</span>
          <progress />
          {interrupted}
        </p>
      ) : (
        <p className="translation-note">
          <span>
            正在用 {progress.model} 翻译：已译 <Figure>{progress.translated}</Figure> /{" "}
            <Figure>{progress.total}</Figure> 段
          </span>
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
          原文已是{languageName}，不用翻译，下面是原文。
          <button className="bare" onClick={translation.anew}>
            仍然翻译
          </button>
        </p>
      );
    case "translated":
      return (
        <p className="translation-note finished">
          <span className="made-by" title={modelsOf(translation.blocks)}>
            已译完 · {modelsOf(translation.blocks)}
            <span className="cost"> · {translationCost(translation)}</span>
          </span>
          <AnewControl translation={translation} kept={translation.blocks.size} />
        </p>
      );
  }
}

// Translating anew throws away every block translated so far, so it is asked for twice: the
// first press says what is lost, and only the second translates anew. The question takes the
// keyboard, and given up, hands it back to the press that asked.
function AnewControl({ translation, kept }: { translation: TranslationState; kept: number }) {
  const [asking, setAsking] = useState<"not yet" | "now" | "given up">("not yet");
  const giveUp = () => setAsking("given up");
  if (asking !== "now") {
    return (
      <button className="bare" autoFocus={asking === "given up"} onClick={() => setAsking("now")}>
        全部重新翻译
      </button>
    );
  }
  return (
    <span
      className="anew-asking"
      role="group"
      aria-label="确认全部重新翻译"
      onKeyDown={(event) => event.key === "Escape" && giveUp()}
    >
      <span>
        {translation.model === undefined ? "" : `用 ${translation.model} `}重新翻译会丢掉现有的{" "}
        <Figure>{kept}</Figure> 段译文，要等新的译文从头译出。
      </span>
      <button
        className="primary"
        onClick={() => {
          giveUp();
          translation.anew();
        }}
      >
        丢掉并重新翻译
      </button>
      <button className="quiet" autoFocus onClick={giveUp}>
        取消
      </button>
    </span>
  );
}
