import { useState, type ReactNode } from "react";
import { Popup, useToggled, type Opening } from "./menu";
import { MODEL_WORDS, ModelRows, offersModels, type ModelChoice } from "./modelchoice";
import { Chevron, Sign } from "./signs";
import { useWords, type Words } from "./words";
import { ZoomControl, type ZoomKind } from "./zoom";
import "./display.css";

const NAME: Words = { zh: "显示与翻译", en: "Display and translation" };
const WHAT_HAPPENS: Words = {
  zh:
    "重新读取会再次抓取这一篇的网页，或从保存的文件再读一遍；PDF 和录音可能需要几分钟。" +
    "读取期间这里仍显示现在的内容。读完后若内容有变，会成为新的版本，已做的高亮会在新的内容里重新查找。",
  en:
    "Reading again fetches this item's web page again, or reads the kept file again; a PDF or a " +
    "recording may take a few minutes. Meanwhile what is here now stays on show. If the reading " +
    "brings changes, it becomes a new revision, and your highlights are looked for again in it.",
};
const ASKING: Words = { zh: "确认重新读取", en: "Confirm reading again" };
const START: Words = { zh: "开始重新读取", en: "Start reading again" };
const CANCEL: Words = { zh: "取消", en: "Cancel" };
const READ_AGAIN: Words = { zh: "重新读取", en: "Read again" };
const READING_AGAIN: Words = { zh: "正在重新读取…", en: "Reading again…" };
const COST: Words = { zh: "这一篇的译文：", en: "This item's translation: " };

// How the reader shows a source, behind one press in its bar: the size of the view on show, where
// it has one; the model that translates, where it can be chosen; and that the source be read
// again.
export function DisplayControl({
  size,
  models,
  cost,
  rereading,
  onReadAgain,
}: {
  size: ZoomKind | undefined;
  // None for an earlier revision, which is not translated.
  models: ModelChoice | undefined;
  // What the translation on show cost, if it is finished, which a narrow status line leaves out.
  cost: ReactNode;
  // A reading of the source is under way.
  rereading: boolean;
  onReadAgain: () => void;
}) {
  const say = useWords();
  const { control, opening, leave } = useToggled("right");
  // What the popover was turned to since it opened on the settings: the question before the source
  // is read again, or back from it.
  const [turned, setTurned] = useState<{ in: Opening; to: "question" | "settings" }>();
  const to = turned?.in === opening ? turned?.to : undefined;
  const turn = (next: "question" | "settings") =>
    opening !== undefined && setTurned({ in: opening, to: next });
  const asking = to === "question" && !rereading;

  const choice = models !== undefined && offersModels(models) ? models : undefined;
  return (
    <>
      <button
        className="display-control quiet"
        aria-label={`Aa ${say(NAME)}`}
        aria-haspopup="dialog"
        title={say(NAME)}
        {...control}
      >
        <span className="aa">Aa</span>
        <Chevron />
      </button>
      {opening !== undefined && (
        <Popup
          key={String(asking)}
          opening={opening}
          role="dialog"
          label={say(asking ? ASKING : NAME)}
          asks={asking}
          onLeave={(byKey) => (asking && byKey ? turn("settings") : leave(byKey))}
        >
          {asking ? (
            <>
              <p>{say(WHAT_HAPPENS)}</p>
              <div className="choices">
                <button
                  className="primary"
                  data-autofocus
                  onClick={() => {
                    leave(true);
                    onReadAgain();
                  }}
                >
                  {say(START)}
                </button>
                <button className="quiet" onClick={() => turn("settings")}>
                  {say(CANCEL)}
                </button>
              </div>
            </>
          ) : (
            <>
              {size !== undefined && (
                <>
                  <ZoomControl kind={size} />
                  <div role="separator" />
                </>
              )}
              {choice !== undefined && (
                <ModelRows
                  choice={choice}
                  label={say(MODEL_WORDS.translation.label)}
                  explanation={say(MODEL_WORDS.translation.explanation)}
                />
              )}
              {cost !== undefined && (
                <p className="menu-explanation">
                  {say(COST)}
                  {cost}
                </p>
              )}
              {(choice !== undefined || cost !== undefined) && <div role="separator" />}
              <button
                type="button"
                className="entry"
                aria-disabled={rereading}
                data-autofocus={to === "settings" ? "" : undefined}
                onClick={() => !rereading && turn("question")}
              >
                <Sign of="again" />
                {say(rereading ? READING_AGAIN : READ_AGAIN)}
              </button>
            </>
          )}
        </Popup>
      )}
    </>
  );
}
