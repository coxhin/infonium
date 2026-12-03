import { useEffect, useId, useState, type KeyboardEvent } from "react";
import { readModels, type ModelsOffered } from "./client";
import { movedAmong, Popup, useToggled } from "./menu";
import {
  changePreferences,
  forgetRefusal,
  NOT_CHANGED,
  refusedOf,
  usePreferences,
  usePreferencesHeld,
} from "./preferences";
import { Chevron } from "./signs";
import { useWords, type Words } from "./words";
import "./modelchoice.css";

// The models the reader has work done with, each one of those the service offers: one that
// translates documents, and one that writes digests, answers questions and translates one
// block again. Each is a preference of the owner's (preferences.ts), which the service applies:
// a model it no longer offers, or cannot reach, gives way there to the default.
export type Purpose = "translation" | "answering";

const PREFERENCES = {
  translation: "translation_model",
  answering: "answering_model",
} as const satisfies Record<Purpose, string>;
const UNREADY = { zh: "（没有填 key）", en: " (no key set)" };

// What each choice of the model is called, and what the model chosen does, wherever it is
// offered.
export const MODEL_WORDS = {
  translation: {
    label: { zh: "翻译模型", en: "Translation model" },
    explanation: {
      zh: "开始、继续或全部重新翻译时用这个模型",
      en: "Starts an item's translation, goes on translating or translates it all again",
    },
  },
  answering: {
    label: { zh: "摘要和对话的模型", en: "Model for digests and chat" },
    explanation: {
      zh: "生成摘要、回答问题和单段重译（↻）时用这个模型；已有的摘要不会重写",
      en: "Writes digests, answers questions and translates one paragraph again (↻); digests already written are not rewritten",
    },
  },
} as const satisfies Record<Purpose, { label: Words; explanation: Words }>;

export type ModelChoice = {
  purpose: Purpose;
  // The models the service offers, once it has said them.
  offered: ModelsOffered | undefined;
  // The model the work is asked of; none until the preferences are read, when the service asks
  // the owner's.
  chosen: string | undefined;
  choose: (model: string) => void;
};

// The service offers the same models until it starts again, so they are asked for once.
let offeredOnce: ModelsOffered | undefined;

export function useModelChoice(purpose: Purpose): ModelChoice {
  const preferences = usePreferences();
  const [offered, setOffered] = useState(offeredOnce);
  useEffect(() => {
    if (offeredOnce !== undefined) {
      return;
    }
    let current = true;
    // Without the list there is nothing to choose from: the choice stays off the page, and
    // the work is asked of the model the owner prefers.
    readModels().then(
      (read) => {
        offeredOnce = read;
        if (current) {
          setOffered(read);
        }
      },
      () => undefined,
    );
    return () => {
      current = false;
    };
  }, []);
  return {
    purpose,
    offered,
    chosen: preferences?.[PREFERENCES[purpose]],
    choose: (model) => changePreferences({ [PREFERENCES[purpose]]: model }),
  };
}

// A choice of the model can be made where the service offers more than one, once the preferences
// say which is chosen. One it cannot reach is offered, and says so, but cannot be chosen.
export function offersModels(choice: ModelChoice): boolean {
  return (
    choice.offered !== undefined && choice.offered.models.length > 1 && choice.chosen !== undefined
  );
}

// What a choice of the model is called, and what the model chosen does.
type Named = { choice: ModelChoice; label: string; explanation: string };

// A choice of the model as rows, under what it is called and what the model does: one for each
// model, the chosen one ticked. In a menu they are its items. Among settings the arrows move the
// keyboard among them as in a menu, and Tab takes it to one of them, the last it was on or the
// chosen one. A model is chosen by a press. Why a choice was refused is said under them until they
// are left.
export function ModelRows({
  choice: { purpose, offered, chosen, choose },
  label,
  explanation,
  inMenu = false,
  onChosen,
}: Named & { inMenu?: boolean; onChosen?: () => void }) {
  const say = useWords();
  const explanationId = useId();
  const [visited, setVisited] = useState(chosen);
  const refused = refusedOf(usePreferencesHeld().refusal, [PREFERENCES[purpose]]);
  useEffect(() => () => forgetRefusal([PREFERENCES[purpose]]), [purpose]);

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    const ready = event.currentTarget.querySelectorAll<HTMLElement>(
      'button:not([aria-disabled="true"])',
    );
    if (movedAmong(event, [...ready])) {
      event.preventDefault();
    }
  }

  return (
    <>
      <p className="menu-heading" aria-hidden="true">
        {label}
      </p>
      <p id={explanationId} className="menu-explanation">
        {explanation}
      </p>
      <div
        role={inMenu ? "group" : "radiogroup"}
        aria-label={label}
        aria-describedby={explanationId}
        onKeyDown={inMenu ? undefined : onKeyDown}
      >
        {offered?.models.map(({ name, ready }) => (
          <button
            key={name}
            type="button"
            role={inMenu ? "menuitemradio" : "radio"}
            aria-checked={name === chosen}
            aria-disabled={!ready}
            tabIndex={!inMenu && name === (visited ?? chosen) ? 0 : -1}
            onFocus={() => setVisited(name)}
            onClick={() => {
              if (ready) {
                choose(name);
                onChosen?.();
              }
            }}
          >
            {ready ? name : `${name}${say(UNREADY)}`}
          </button>
        ))}
      </div>
      {refused !== undefined && (
        <p className="menu-explanation failed" role="alert">
          {say(NOT_CHANGED)}
          {refused}
        </p>
      )}
    </>
  );
}

// A choice of the model as a press that says the one chosen and opens a menu of them; none where
// there is nothing to choose.
export function ModelMenu({ choice, label, explanation }: Named) {
  const { control, opening, leave } = useToggled("right");
  if (!offersModels(choice)) {
    return null;
  }
  return (
    <>
      <button
        className="model-choice quiet"
        aria-label={`${label}：${choice.chosen}`}
        aria-haspopup="menu"
        title={`${label}：${choice.chosen}`}
        {...control}
      >
        <span>{choice.chosen}</span>
        <Chevron />
      </button>
      {opening !== undefined && (
        <Popup opening={opening} role="menu" label={label} onLeave={leave}>
          <ModelRows
            choice={choice}
            label={label}
            explanation={explanation}
            inMenu
            onChosen={() => leave(true)}
          />
        </Popup>
      )}
    </>
  );
}
