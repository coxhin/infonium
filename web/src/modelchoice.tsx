import { useEffect, useId, useState, useSyncExternalStore, type KeyboardEvent } from "react";
import { readModels, type ModelsOffered } from "./client";
import { movedAmong, Popup, useToggled } from "./menu";
import { Sign } from "./sign";
import "./modelchoice.css";

// The models the reader has work done with, each one of those the service offers: one that
// translates documents, and one that writes digests, answers questions and translates one
// block again. Like the setting, each choice is the reader's, not an item's: it stays as it
// was chosen when another item is opened, and over a reload of the page.
export type Purpose = "translation" | "answering";

const CHOICE_KEYS: Record<Purpose, string> = {
  translation: "infonium.translationModel",
  answering: "infonium.answeringModel",
};

export type ModelChoice = {
  // The models the service offers, once it has said them.
  offered: ModelsOffered | undefined;
  // The model the work is asked of; none: the service's default.
  chosen: string | undefined;
  choose: (model: string) => void;
};

const listeners = new Set<() => void>();
// The service offers the same models until it starts again, so they are asked for once.
let offeredOnce: ModelsOffered | undefined;

// Another window of the app that changes a choice changes it here too.
function onChoiceChange(notify: () => void): () => void {
  listeners.add(notify);
  addEventListener("storage", notify);
  return () => {
    listeners.delete(notify);
    removeEventListener("storage", notify);
  };
}

// The model chosen earlier is asked of as long as the service offers it ready; one it no longer
// offers, or cannot reach, gives way to the default. Before the service has said what it
// offers, the model chosen earlier is taken as it is, so that work that starts at once is
// done with it.
function chosenModel(
  stored: string | null,
  offered: ModelsOffered | undefined,
  purpose: Purpose,
): string | undefined {
  if (offered === undefined) {
    return stored ?? undefined;
  }
  const usable = offered.models.some((model) => model.name === stored && model.ready);
  return usable && stored !== null ? stored : offered[purpose];
}

export function useModelChoice(purpose: Purpose): ModelChoice {
  const key = CHOICE_KEYS[purpose];
  const stored = useSyncExternalStore(onChoiceChange, () => localStorage.getItem(key));
  const [offered, setOffered] = useState(offeredOnce);
  useEffect(() => {
    if (offeredOnce !== undefined) {
      return;
    }
    let current = true;
    // Without the list there is nothing to choose from: the choice stays off the page, and
    // the work is asked of the model chosen earlier, or of the default.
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
    offered,
    chosen: chosenModel(stored, offered, purpose),
    choose: (model) => {
      localStorage.setItem(key, model);
      listeners.forEach((notify) => notify());
    },
  };
}

// A choice of the model can be made where the service offers more than one. One it cannot reach is
// offered, and says so, but cannot be chosen.
export function offersModels(choice: ModelChoice): boolean {
  return choice.offered !== undefined && choice.offered.models.length > 1;
}

// What a choice of the model is called, and what the model chosen does.
type Named = { choice: ModelChoice; label: string; explanation: string };

// A choice of the model as rows, under what it is called and what the model does: one for each
// model, the chosen one ticked. In a menu they are its items. Among settings the arrows move the
// keyboard among them as in a menu, and Tab takes it to one of them, the last it was on or the
// chosen one. A model is chosen by a press.
export function ModelRows({
  choice: { offered, chosen, choose },
  label,
  explanation,
  inMenu = false,
  onChosen,
}: Named & { inMenu?: boolean; onChosen?: () => void }) {
  const explanationId = useId();
  const [visited, setVisited] = useState(chosen);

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
            {ready ? name : `${name}（没有填 key）`}
          </button>
        ))}
      </div>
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
        <Sign name="chevron" />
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
