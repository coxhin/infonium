import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { readReadingLanguages, requestReason, type ReadingLanguages } from "./client";
import { movedAmong } from "./menu";
import { MODEL_WORDS, ModelRows, useModelChoice } from "./modelchoice";
import {
  changePreferences,
  forgetRefusal,
  NOT_CHANGED,
  readPreferences,
  refusedOf,
  usePreferencesHeld,
} from "./preferences";
import { ReaderPane } from "./readerpane";
import { setRoomAside } from "./scrolling";
import { useOneColumn } from "./windowwidth";
import { useWords, type InterfaceLanguage } from "./words";
import "./settingspage.css";

const TITLE = { zh: "设置", en: "Settings" };
const INTERFACE = {
  heading: { zh: "界面语言", en: "Interface language" },
  line: {
    zh: "菜单、按钮和提示用这种语言。",
    en: "Menus, buttons and messages are in this language.",
  },
};
// Each language of the interface by its own name, whichever is on show.
const INTERFACE_NAMES: Record<InterfaceLanguage, string> = { zh: "中文", en: "English" };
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
const ON = { zh: "开", en: "On" };
const OFF = { zh: "关", en: "Off" };
const READING_THEM = { zh: "正在读取设置…", en: "Reading the settings…" };
const UNREAD = { zh: "读不到设置：", en: "The settings could not be read: " };
const LANGUAGES_UNREAD = {
  zh: "读不到可选的语言：",
  en: "The languages offered could not be read: ",
};
const MODELS_UNREAD = { zh: "正在读取模型…", en: "Reading the models…" };
const AGAIN = { zh: "再试一次", en: "Try again" };
// The preferences whose refusal the page's groups say; the model rows say their own.
const GROUPS_REFUSED = ["interface_language", "reading_language", "translate_on_opening"] as const;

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

// One group of the page: its heading, a line that says what it does, its choice, and why a change
// of it was refused, if one was.
function Group({
  heading,
  line,
  refused,
  children,
}: {
  heading: string;
  line: string;
  refused: string | undefined;
  children: (named: { labelledBy: string; describedBy: string }) => ReactNode;
}) {
  const say = useWords();
  const headingId = useId();
  const lineId = useId();
  return (
    <section className="setting" aria-labelledby={headingId}>
      <h3 id={headingId}>{heading}</h3>
      <p id={lineId} className="setting-line">
        {line}
      </p>
      {children({ labelledBy: headingId, describedBy: lineId })}
      {refused !== undefined && (
        <p className="status failed" role="alert">
          {say(NOT_CHANGED)}
          {refused}
        </p>
      )}
    </section>
  );
}

// A choice among a few, as a track of parts, one chosen. The arrows move the keyboard among them,
// Tab takes it to the one chosen, and a press chooses.
function Parts<Value extends string | boolean>({
  labelledBy,
  describedBy,
  parts,
  chosen,
  onChoose,
}: {
  labelledBy: string;
  describedBy: string;
  parts: { value: Value; name: string; lang?: string }[];
  chosen: Value;
  onChoose: (value: Value) => void;
}) {
  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    const buttons = [...event.currentTarget.querySelectorAll<HTMLElement>("button")];
    const at = buttons.indexOf(document.activeElement as HTMLElement);
    const steps: Record<string, number | undefined> = {
      ArrowRight: at + 1,
      ArrowDown: at + 1,
      ArrowLeft: at - 1,
      ArrowUp: at - 1,
      Home: 0,
      End: buttons.length - 1,
    };
    const step = steps[event.key];
    if (step !== undefined) {
      event.preventDefault();
      buttons[(step + buttons.length) % buttons.length]?.focus();
    }
  }
  return (
    <div
      className="seg"
      role="radiogroup"
      aria-labelledby={labelledBy}
      aria-describedby={describedBy}
      onKeyDown={onKeyDown}
    >
      {parts.map(({ value, name, lang }) => (
        <button
          key={String(value)}
          type="button"
          role="radio"
          lang={lang}
          aria-checked={value === chosen}
          tabIndex={value === chosen ? 0 : -1}
          onClick={() => onChoose(value)}
        >
          {name}
        </button>
      ))}
    </div>
  );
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

// The settings page, in the reader's place: the owner's preferences, each applied as it is
// chosen, with no press to save them. In one column, where the page stands under the list
// column, it is brought into view as it opens; it takes the keyboard to its title, as a press
// that opened it from the sidebar over the page leaves with the sidebar. Why a choice was refused
// is not said again once the page is left.
export function SettingsPage() {
  const say = useWords();
  const oneColumn = useOneColumn();
  const { preferences, unread, refusal } = usePreferencesHeld();
  const reading = useReadingLanguages();
  const translationChoice = useModelChoice("translation");
  const answeringChoice = useModelChoice("answering");
  const title = useRef<HTMLHeadingElement>(null);
  const page = useRef<HTMLDivElement>(null);

  // The page is brought into view clear of the reader's head, with the room under the head set
  // aside for this scroll wherever the keyboard is: on the press in the list column that opened
  // the page, or on the title, none is (reading.css), and the page would stand under the head.
  useEffect(() => {
    if (oneColumn) {
      setRoomAside(document.documentElement, true);
      page.current?.scrollIntoView({ block: "start" });
      setRoomAside(document.documentElement, false);
    }
    title.current?.focus({ preventScroll: true });
    return () => forgetRefusal(GROUPS_REFUSED);
  }, []);

  return (
    <ReaderPane
      bar={
        <h2 ref={title} className="settings-title" tabIndex={-1}>
          {say(TITLE)}
        </h2>
      }
    >
      <div ref={page} className="settings-page">
        {preferences === undefined ? (
          unread === undefined ? (
            <p className="status">{say(READING_THEM)}</p>
          ) : (
            <p className="status failed">
              {say(UNREAD)}
              {unread}{" "}
              <button className="bare" onClick={readPreferences}>
                {say(AGAIN)}
              </button>
            </p>
          )
        ) : (
          <>
            <Group
              heading={say(INTERFACE.heading)}
              line={say(INTERFACE.line)}
              refused={refusedOf(refusal, ["interface_language"])}
            >
              {({ labelledBy, describedBy }) => (
                <Parts
                  labelledBy={labelledBy}
                  describedBy={describedBy}
                  parts={(Object.keys(INTERFACE_NAMES) as InterfaceLanguage[]).map((language) => ({
                    value: language,
                    name: INTERFACE_NAMES[language],
                    lang: language,
                  }))}
                  chosen={preferences.interface_language}
                  onChoose={(language) => changePreferences({ interface_language: language })}
                />
              )}
            </Group>
            <Group
              heading={say(READING.heading)}
              line={say(READING.line)}
              refused={refusedOf(refusal, ["reading_language"])}
            >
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
                  </>
                )
              }
            </Group>
            <Group
              heading={say(ON_OPENING.heading)}
              line={say(ON_OPENING.line)}
              refused={refusedOf(refusal, ["translate_on_opening"])}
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
          </>
        )}
      </div>
    </ReaderPane>
  );
}
