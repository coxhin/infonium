import { useSyncExternalStore } from "react";
import { kept } from "./browserkeeping";
import { linkedItem } from "./links";
import { useWords, type Words } from "./words";

// Which words the reader shows a source in: those it was written in, their translation, or
// both, each block followed by its translation.
export type Setting = "source" | "translation" | "both";

export const SETTING_NAMES: Record<Setting, Words> = {
  source: { zh: "原文", en: "Source" },
  translation: { zh: "译文", en: "Translation" },
  both: { zh: "对照", en: "Both" },
};
const SETTINGS = Object.keys(SETTING_NAMES) as Setting[];
const DEFAULT_SETTING: Setting = "source";
// The setting is the reader's, not an item's: it stays as it was set when another item is
// opened, over a reload of the page, and when an account signs out.
const KEPT_SETTING = kept("setting");
export const LANGUAGE_SHOWN: Words = { zh: "显示的语言", en: "Language shown" };

const listeners = new Set<() => void>();

function tell(): void {
  listeners.forEach((notify) => notify());
}

// An item a search opens at a passage shows the words the passage was found in, for that opening
// alone: the reader's setting is not written. A press on the switch ends it, as the window going
// elsewhere than the item does.
type FoundIn = { itemId: string; setting: Setting };
let foundIn: FoundIn | undefined;

export function showFoundIn(itemId: string, setting: Setting): void {
  if (foundIn === undefined) {
    addEventListener("hashchange", leftFoundIn);
  }
  foundIn = { itemId, setting };
  tell();
}

function dropFoundIn(): void {
  if (foundIn !== undefined) {
    foundIn = undefined;
    removeEventListener("hashchange", leftFoundIn);
    tell();
  }
}

function leftFoundIn(): void {
  if (linkedItem(location.hash)?.itemId !== foundIn?.itemId) {
    dropFoundIn();
  }
}

function isSetting(value: string | null): value is Setting {
  return SETTINGS.some((setting) => setting === value);
}

function storedSetting(): Setting {
  const value = KEPT_SETTING.read();
  return isSetting(value) ? value : DEFAULT_SETTING;
}

// Another window of the app that changes the setting changes it here too.
function onSettingChange(notify: () => void): () => void {
  listeners.add(notify);
  addEventListener("storage", notify);
  return () => {
    listeners.delete(notify);
    removeEventListener("storage", notify);
  };
}

function chooseSetting(setting: Setting): void {
  KEPT_SETTING.keep(setting);
  tell();
}

// The setting an item is shown in: the reader's, or the words a search found the item in, where
// it opened the item and the reader's shows not both.
export function useSetting(itemId: string): Setting {
  const stored = useSyncExternalStore(onSettingChange, storedSetting);
  const found = useSyncExternalStore(onSettingChange, () => foundIn);
  return found?.itemId === itemId && stored !== "both" ? found.setting : stored;
}

// The switch in an item's reader. A press on a setting that shows the translation, the one on
// already too, asks for the item's translation.
export function SettingSwitch({
  setting,
  onChoosing,
  onTranslationAsked,
}: {
  setting: Setting;
  onChoosing?: (setting: Setting) => void;
  onTranslationAsked: () => void;
}) {
  const say = useWords();
  return (
    <div className="setting-switch seg" role="group" aria-label={say(LANGUAGE_SHOWN)}>
      {SETTINGS.map((choice) => (
        <button
          key={choice}
          aria-pressed={setting === choice}
          onClick={() => {
            onChoosing?.(choice);
            dropFoundIn();
            chooseSetting(choice);
            if (choice !== "source") {
              onTranslationAsked();
            }
          }}
        >
          {say(SETTING_NAMES[choice])}
        </button>
      ))}
    </div>
  );
}
