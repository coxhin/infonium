import { useState, type ReactNode } from "react";
import { Popup, useToggled, type Opening } from "./menu";
import { MODEL_WORDS, ModelRows, offersModels, type ModelChoice } from "./modelchoice";
import { Chevron, Sign } from "./signs";
import { ZoomControl, type ZoomKind } from "./zoom";
import "./display.css";

const NAME = "显示与翻译";
const WHAT_HAPPENS =
  "重新读取会再次抓取这一篇的网页，或从保存的文件再读一遍；PDF 和录音可能需要几分钟。" +
  "读取期间这里仍显示现在的内容。读完后若内容有变，会成为新的版本，已做的高亮会在新的内容里重新查找。";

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
        aria-label={`Aa ${NAME}`}
        aria-haspopup="dialog"
        title={NAME}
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
          label={asking ? "确认重新读取" : NAME}
          asks={asking}
          onLeave={(byKey) => (asking && byKey ? turn("settings") : leave(byKey))}
        >
          {asking ? (
            <>
              <p>{WHAT_HAPPENS}</p>
              <div className="choices">
                <button
                  className="primary"
                  data-autofocus
                  onClick={() => {
                    leave(true);
                    onReadAgain();
                  }}
                >
                  开始重新读取
                </button>
                <button className="quiet" onClick={() => turn("settings")}>
                  取消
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
                  label={MODEL_WORDS.translation.label.zh}
                  explanation={MODEL_WORDS.translation.explanation.zh}
                />
              )}
              {cost !== undefined && <p className="menu-explanation">这一篇的译文：{cost}</p>}
              {(choice !== undefined || cost !== undefined) && <div role="separator" />}
              <button
                type="button"
                className="entry"
                aria-disabled={rereading}
                data-autofocus={to === "settings" ? "" : undefined}
                onClick={() => !rereading && turn("question")}
              >
                <Sign of="again" />
                {rereading ? "正在重新读取…" : "重新读取"}
              </button>
            </>
          )}
        </Popup>
      )}
    </>
  );
}
