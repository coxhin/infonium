import { useEffect, useState, type ReactNode } from "react";
import { readReadingLanguages, requestReason, type ReadingLanguages } from "./client";
import { TRY_AGAIN } from "./commonwords";
import { movedAmong } from "./menu";
import { ChatEffort, MODEL_WORDS, ModelRows, useModelChoice } from "./modelchoice";
import { Parts } from "./parts";
import { changePreferences, readPreferences, usePreferencesHeld, useRefused } from "./preferences";
import { Group } from "./settinggroup";
import { interfaceParts, useWords } from "./words";
import "./preferencegroups.css";

// The groups of the owner's preferences, each applied as it is chosen, with no press to save
// them: on the settings page, and on the welcome an account sees once, each a Group
// (settinggroup.tsx).

const INTERFACE = {
  heading: { zh: "界面语言", en: "Interface language" },
  line: {
    zh: "菜单、按钮和提示用这种语言。",
    en: "Menus, buttons and messages are in this language.",
  },
};
const READING = {
  heading: { zh: "译文和摘要的语言", en: "Language of translations and digests" },
  line: {
    zh: "新的译文和摘要用这种语言写。每种语言的译文分开保存，已经写好的摘要不会重写；对话用提问的语言回答。",
    en: "New translations and digests are written in this language. Each language's translation is kept apart, and digests already written are not rewritten; the chat answers in the language of the question.",
  },
};
const MODELS = {
  heading: { zh: "模型", en: "Models" },
  line: { zh: "每种工作交给哪个模型做。", en: "The model that does each kind of work." },
};
const ON_OPENING = {
  heading: { zh: "打开时自动翻译", en: "Translate on opening" },
  line: {
    zh: "开：打开一篇时，开关在译文或对照上就开始翻译。关：打开时不翻译，在这一篇里按译文、对照或状态栏里的翻译，才开始翻译。",
    en: "On: an item opened with the switch on Translation or Both is translated at once. Off: opening translates nothing; an item is translated when you press Translation or Both in it, or Translate in the status line.",
  },
};
const AUTO_FLASH = {
  heading: { zh: "自动写快讯", en: "Write flashes automatically" },
  line: {
    zh: "开：订阅带来的新来源读进来后，就在后台写好快讯。关：在列表里按「写快讯」时再写。",
    en: "On: once an item a subscription brings is read in, its flash is written in the background. Off: a flash is written when you press Write flash in a list.",
  },
};
const AUTO_PDF_WORKS = {
  heading: { zh: "自动识别 PDF 篇目", en: "Identify works in PDFs automatically" },
  line: {
    zh: "本机先筛选疑似合集，再由智谱 GLM-5.3-Flash 根据目录、标题、页码和必要的短摘录识别篇目，可能产生费用。关闭后仍可从阅读器的「⋯」手动识别。",
    en: "For likely collections, send the contents, headings, page numbers and short excerpts as needed to Zhipu’s GLM-5.3-Flash. Charges may apply. You can also ask from the reader’s ⋯ menu.",
  },
};
const ON = { zh: "开", en: "On" };
const OFF = { zh: "关", en: "Off" };
const READING_THEM = { zh: "正在读取设置…", en: "Reading the settings…" };
const UNREAD = { zh: "读不到设置：", en: "The settings could not be read: " };
const LANGUAGES_UNREAD = {
  zh: "读不到可选的语言：",
  en: "The languages offered could not be read: ",
};
const MODELS_UNREAD = { zh: "正在读取模型…", en: "Reading the models…" };

// The languages offered are the same until the service starts again, so they are asked for once.
let languagesOnce: ReadingLanguages | undefined;

function useReadingLanguages(): { languages: ReadingLanguages | undefined; unread?: string } {
  const [read, setRead] = useState<{ languages: ReadingLanguages | undefined; unread?: string }>({
    languages: languagesOnce,
  });
  useEffect(() => {
    if (languagesOnce !== undefined) {
      return undefined;
    }
    let current = true;
    readReadingLanguages().then(
      (languages) => {
        languagesOnce = languages;
        if (current) {
          setRead({ languages });
        }
      },
      (error: unknown) => current && setRead({ languages: undefined, unread: requestReason(error) }),
    );
    return () => {
      current = false;
    };
  }, []);
  return read;
}

// The reading languages as rows, under their own names, the one chosen ticked; the arrows move
// the keyboard among them, and a press chooses.
function LanguageRows({
  labelledBy,
  describedBy,
  languages,
  chosen,
}: {
  labelledBy: string;
  describedBy: string;
  languages: ReadingLanguages;
  chosen: string;
}) {
  const [visited, setVisited] = useState(chosen);
  return (
    <div
      className="choice-rows reading-languages"
      role="radiogroup"
      aria-labelledby={labelledBy}
      aria-describedby={describedBy}
      onKeyDown={(event) => {
        const rows = [...event.currentTarget.querySelectorAll<HTMLElement>("button")];
        if (movedAmong(event, rows)) {
          event.preventDefault();
        }
      }}
    >
      {languages.languages.map(({ name, tag }) => (
        <button
          key={name}
          type="button"
          role="radio"
          lang={tag}
          aria-checked={name === chosen}
          tabIndex={name === visited ? 0 : -1}
          onFocus={() => setVisited(name)}
          onClick={() => changePreferences({ reading_language: name })}
        >
          {name}
        </button>
      ))}
    </div>
  );
}

// Each group of the preferences, for a page to put in the order and the parts it shows them in.
export type PreferenceParts = {
  interfaceLanguage: ReactNode;
  readingLanguage: ReactNode;
  models: ReactNode;
  onOpening: ReactNode;
  autoFlash: ReactNode;
  autoPdfWorks: ReactNode;
};

function oneAfterAnother(parts: PreferenceParts): ReactNode {
  return (
    <>
      {parts.interfaceLanguage}
      {parts.readingLanguage}
      {parts.models}
      {parts.onOpening}
      {parts.autoFlash}
      {parts.autoPdfWorks}
    </>
  );
}

// The groups of the preferences: the interface's language, the language of translations and
// digests, the models, whether opening an item translates it, and whether the flashes of the
// items subscriptions bring are written by themselves, one after another or as the page arranges
// them. Why a choice was refused is not said again once they are left.
export function PreferenceGroups({
  arranged = oneAfterAnother,
}: {
  arranged?: (parts: PreferenceParts) => ReactNode;
}) {
  const say = useWords();
  const { preferences, unread } = usePreferencesHeld();
  // Each group says why a choice of its own was refused; the model rows say their own.
  const interfaceRefused = useRefused("interface_language");
  const readingRefused = useRefused("reading_language");
  const onOpeningRefused = useRefused("translate_on_opening");
  const autoFlashRefused = useRefused("auto_flash");
  const autoPdfWorksRefused = useRefused("auto_pdf_works");
  const reading = useReadingLanguages();
  const translationChoice = useModelChoice("translation");
  const answeringChoice = useModelChoice("answering");

  if (preferences === undefined) {
    return unread === undefined ? (
      <p className="status">{say(READING_THEM)}</p>
    ) : (
      <p className="status failed">
        {say(UNREAD)}
        {unread}{" "}
        <button className="bare" onClick={readPreferences}>
          {say(TRY_AGAIN)}
        </button>
      </p>
    );
  }
  return arranged({
    interfaceLanguage: (
      <Group heading={say(INTERFACE.heading)} line={say(INTERFACE.line)} refused={interfaceRefused}>
        {({ labelledBy, describedBy }) => (
          <Parts
            labelledBy={labelledBy}
            describedBy={describedBy}
            parts={interfaceParts()}
            chosen={preferences.interface_language}
            onChoose={(language) => changePreferences({ interface_language: language })}
          />
        )}
      </Group>
    ),
    readingLanguage: (
      <Group heading={say(READING.heading)} line={say(READING.line)} refused={readingRefused}>
        {({ labelledBy, describedBy }) =>
          reading.languages === undefined ? (
            <p className={reading.unread === undefined ? "status" : "status failed"}>
              {reading.unread === undefined
                ? say(READING_THEM)
                : `${say(LANGUAGES_UNREAD)}${reading.unread}`}
            </p>
          ) : (
            <LanguageRows
              labelledBy={labelledBy}
              describedBy={describedBy}
              languages={reading.languages}
              chosen={preferences.reading_language}
            />
          )
        }
      </Group>
    ),
    models: (
      <Group heading={say(MODELS.heading)} line={say(MODELS.line)} refused={undefined}>
        {() =>
          translationChoice.offered === undefined ? (
            <p className="status">{say(MODELS_UNREAD)}</p>
          ) : (
            <>
              <div className="choice-rows">
                <ModelRows
                  choice={translationChoice}
                  label={say(MODEL_WORDS.translation.label)}
                  explanation={say(MODEL_WORDS.translation.explanation)}
                />
              </div>
              <div className="choice-rows">
                <ModelRows
                  choice={answeringChoice}
                  label={say(MODEL_WORDS.answering.label)}
                  explanation={say(MODEL_WORDS.answering.explanation)}
                />
              </div>
              <ChatEffort choice={answeringChoice} inSettings />
            </>
          )
        }
      </Group>
    ),
    onOpening: (
      <Group
        heading={say(ON_OPENING.heading)}
        line={say(ON_OPENING.line)}
        refused={onOpeningRefused}
      >
        {({ labelledBy, describedBy }) => (
          <Parts
            labelledBy={labelledBy}
            describedBy={describedBy}
            parts={[
              { value: true, name: say(ON) },
              { value: false, name: say(OFF) },
            ]}
            chosen={preferences.translate_on_opening}
            onChoose={(on) => changePreferences({ translate_on_opening: on })}
          />
        )}
      </Group>
    ),
    autoPdfWorks: (
      <Group
        heading={say(AUTO_PDF_WORKS.heading)}
        line={say(AUTO_PDF_WORKS.line)}
        refused={autoPdfWorksRefused}
      >
        {({ labelledBy, describedBy }) => (
          <Parts
            labelledBy={labelledBy}
            describedBy={describedBy}
            parts={[
              { value: true, name: say(ON) },
              { value: false, name: say(OFF) },
            ]}
            chosen={preferences.auto_pdf_works}
            onChoose={(on) => changePreferences({ auto_pdf_works: on })}
          />
        )}
      </Group>
    ),
    autoFlash: (
      <Group
        heading={say(AUTO_FLASH.heading)}
        line={say(AUTO_FLASH.line)}
        refused={autoFlashRefused}
      >
        {({ labelledBy, describedBy }) => (
          <Parts
            labelledBy={labelledBy}
            describedBy={describedBy}
            parts={[
              { value: true, name: say(ON) },
              { value: false, name: say(OFF) },
            ]}
            chosen={preferences.auto_flash}
            onChoose={(on) => changePreferences({ auto_flash: on })}
          />
        )}
      </Group>
    ),
  });
}
