import { useRef, useState, type ReactNode } from "react";
import { Popup, togglingAt, type Opening } from "./menu";
import { ModelRows, offersModels, type ModelChoice } from "./modelchoice";
import { Sign } from "./sign";
import { ZoomControl, zoomName, type ZoomKind } from "./zoom";
import "./display.css";

const NAME = "显示与翻译";
const MODEL_DOES = "开始、继续或全部重新翻译时用这个模型";
const WHAT_HAPPENS =
  "重新读取会再次抓取这一篇的网页，或从保存的文件再读一遍；PDF 和录音可能需要几分钟。" +
  "读取期间这里仍显示现在的内容。读完后若内容有变，会成为新的版本，已做的高亮会在新的内容里重新查找。";

// What is open under Aa: the settings, which the keyboard may come back to on 重新读取; or the
// question before the source is read again.
type Open = { opening: Opening; on: "settings" | "returned" | "question" };

// The question before the source is read again, which says first what will happen. Given up by a
// press or by Escape, it leads back to the settings.
function RereadingQuestion({
  opening,
  onBegin,
  onBack,
  onLeave,
}: {
  opening: Opening;
  onBegin: () => void;
  onBack: () => void;
  onLeave: () => void;
}) {
  return (
    <Popup
      opening={opening}
      role="dialog"
      label="确认重新读取"
      onLeave={(byKey) => (byKey ? onBack() : onLeave())}
    >
      <p>{WHAT_HAPPENS}</p>
      <div className="choices">
        <button className="primary" data-autofocus onClick={onBegin}>
          开始重新读取
        </button>
        <button className="quiet" onClick={onBack}>
          取消
        </button>
      </div>
    </Popup>
  );
}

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
  const [open, setOpen] = useState<Open>();
  const opener = useRef<HTMLButtonElement>(null);

  function close(refocus: boolean) {
    setOpen(undefined);
    if (refocus) {
      opener.current?.focus();
    }
  }

  const choice = models !== undefined && offersModels(models) ? models : undefined;
  return (
    <>
      <button
        ref={opener}
        className="display-control quiet"
        aria-label={`Aa ${NAME}`}
        aria-haspopup="dialog"
        aria-expanded={open !== undefined}
        title={NAME}
        onClick={({ currentTarget }) =>
          open === undefined
            ? setOpen({ opening: togglingAt(currentTarget, "right"), on: "settings" })
            : close(true)
        }
      >
        <span className="aa">Aa</span>
        <Sign name="chevron" />
      </button>
      {open !== undefined && open.on === "question" && !rereading && (
        <RereadingQuestion
          opening={open.opening}
          onBegin={() => {
            close(true);
            onReadAgain();
          }}
          onBack={() => setOpen({ ...open, on: "returned" })}
          onLeave={() => close(false)}
        />
      )}
      {open !== undefined && (open.on !== "question" || rereading) && (
        <Popup opening={open.opening} role="dialog" label={NAME} asks={false} onLeave={close}>
          {size !== undefined && (
            <>
              <div className="size-row">
                <span aria-hidden="true">{zoomName(size)}</span>
                <ZoomControl kind={size} />
              </div>
              <div role="separator" />
            </>
          )}
          {(choice !== undefined || cost !== undefined) && (
            <>
              {choice !== undefined && (
                <ModelRows choice={choice} label="翻译模型" explanation={MODEL_DOES} />
              )}
              {cost !== undefined && <p className="menu-explanation">这一篇的译文：{cost}</p>}
              <div role="separator" />
            </>
          )}
          <button
            type="button"
            className="entry"
            aria-disabled={rereading}
            data-autofocus={open.on === "returned" ? "" : undefined}
            onClick={() => !rereading && setOpen({ ...open, on: "question" })}
          >
            <Sign name="again" />
            {rereading ? "正在重新读取…" : "重新读取"}
          </button>
        </Popup>
      )}
    </>
  );
}
