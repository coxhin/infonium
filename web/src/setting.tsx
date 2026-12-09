import { useSyncExternalStore } from "react";
import { kept } from "./browserkeeping";
import { useWords, type Words } from "./words";

// Which words the reader shows a source in: those it was written in, their translation, or
// both, each block followed by its translation.
export type Setting = "source" | "translation" | "both";

const SETTING_NAMES: Record<Setting, Words> = {
  source: { zh: "原文", en: "Source" },
  translation: { zh: "译文", en: "Translation" },
  both: { zh: "对照", en: "Both" },
};
const SETTINGS = Object.keys(SETTING_NAMES) as Setting[];
const DEFAULT_SETTING: Setting = "source";
// The setting is the reader's, not an item's: it stays as it was set when another item is
// opened, over a reload of the page, and when an account signs out.
const KEPT_SETTING = kept("setting");
const SWITCH_NAME: Words = { zh: "显示的语言", en: "Language shown" };

const listeners = new Set<() => void>();

function isSetting(value: string | null): value is Setting {
  return SETTINGS.some((setting) => setting === value);
}

export function storedSetting(): Setting {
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

// Chosen by the switch, or by a search that opens what it found in the words it found it in.
export function chooseSetting(setting: Setting): void {
  KEPT_SETTING.keep(setting);
  listeners.forEach((notify) => notify());
}

export function useSetting(): Setting {
  return useSyncExternalStore(onSettingChange, storedSetting);
}

// The switch in an item's reader. A press on a setting that shows the translation, the one on
// already too, asks for the item's translation.
export function SettingSwitch({
  setting,
  onTranslationAsked,
}: {
  setting: Setting;
  onTranslationAsked: () => void;
}) {
  const say = useWords();
  return (
    <div className="setting-switch seg" role="group" aria-label={say(SWITCH_NAME)}>
      {SETTINGS.map((choice) => (
        <button
          key={choice}
          aria-pressed={setting === choice}
          onClick={() => {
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
