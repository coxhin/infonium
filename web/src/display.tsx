import { useState, type ReactNode } from "react";
import { Popup, useToggled, type Opening } from "./menu";
import { MODEL_WORDS, ModelRows, offersModels, type ModelChoice } from "./modelchoice";
import { READ_AGAIN, READING_AGAIN, ReadAgainQuestion, type ReadAgain } from "./revisions";
import { SETTING_NAMES, type Setting } from "./setting";
import { Chevron, Sign } from "./signs";
import { useWords, type Words } from "./words";
import { ZoomControl, type ZoomKind } from "./zoom";
import "./display.css";

const NAME: Words = { zh: "显示与翻译", en: "Display and translation" };
const WITH_LANGUAGE: Words<(language: string) => string> = {
  zh: (language) => `显示与翻译：${language}`,
  en: (language) => `Display and translation: ${language}`,
};
const COST: Words = { zh: "这一篇的译文：", en: "This item's translation: " };

// How the reader shows a source, behind one press in its bar: the size of the view on show, where
// it has one; the model that translates, where it can be chosen; and that the source be read
// again.
export function DisplayControl({
  size,
  models,
  cost,
  reread,
  setting,
  children,
}: {
  size: ZoomKind | undefined;
  // None for an earlier revision, which is not translated.
  models: ModelChoice | undefined;
  // What the translation on show cost, if it is finished, which a narrow status line leaves out.
  cost: ReactNode;
  // On a phone, reading again is offered by the item's own menu.
  reread?: ReadAgain;
  // The language on show, named by the phone's control.
  setting?: Setting;
  children?: ReactNode;
}) {
  const say = useWords();
  const { control, opening, leave } = useToggled("right");
  // What the popover was turned to since it opened on the settings: the question before the source
  // is read again, or back from it.
  const [turned, setTurned] = useState<{ in: Opening; to: "question" | "settings" }>();
  const to = turned?.in === opening ? turned?.to : undefined;
  const turn = (next: "question" | "settings") =>
    opening !== undefined && setTurned({ in: opening, to: next });
  const choice = models !== undefined && offersModels(models) ? models : undefined;
  const language = setting === undefined ? undefined : say(SETTING_NAMES[setting]);
  return (
    <>
      <button
        className="display-control quiet"
        aria-label={language === undefined ? `Aa ${say(NAME)}` : say(WITH_LANGUAGE)(language)}
        aria-haspopup="dialog"
        title={say(NAME)}
        {...control}
      >
        {language ?? <span className="aa">Aa</span>}
        <Chevron />
      </button>
      {opening !== undefined &&
        (to === "question" && reread?.underway === false ? (
          <ReadAgainQuestion
            opening={opening}
            onLeave={(byKey) => (byKey ? turn("settings") : leave(false))}
            onCancel={() => turn("settings")}
            onConfirm={() => {
              leave(true);
              reread.start();
            }}
          />
        ) : (
          <Popup opening={opening} role="dialog" label={say(NAME)} asks={false} onLeave={leave}>
            {children}
            {size !== undefined && (
              <>
                <ZoomControl kind={size} />
                {(choice !== undefined || cost !== undefined || reread !== undefined) && (
                  <div role="separator" />
                )}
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
            {reread !== undefined && (
              <>
                {(choice !== undefined || cost !== undefined) && <div role="separator" />}
                <button
                  type="button"
                  className="entry"
                  aria-disabled={reread.underway}
                  data-autofocus={to === "settings" ? "" : undefined}
                  onClick={() => !reread.underway && turn("question")}
                >
                  <Sign of="again" />
                  {say(reread.underway ? READING_AGAIN : READ_AGAIN)}
                </button>
              </>
            )}
          </Popup>
        ))}
    </>
  );
}
