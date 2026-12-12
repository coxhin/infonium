import {
  createContext,
  useContext,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
} from "react";
import { MarkedText } from "./blocks";
import {
  characterUnder,
  lightSentences,
  sentenceAt,
  sentenceRange,
  type Paragraph,
} from "./comparisontext";
import type { SentencePair } from "./sentences";
import { SETTING_NAMES } from "./setting";
import { useOneColumn } from "./windowwidth";
import { useWords, type Words } from "./words";
import "./comparisonpanel.css";

const FOCUS: Words = { zh: "专注阅读", en: "Focus" };
const EXIT: Words = { zh: "退出专注", en: "Exit focus" };
const PREVIOUS: Words = { zh: "上一段", en: "Previous" };
const NEXT: Words = { zh: "下一段", en: "Next" };
const PAPER: Words = { zh: "页面", en: "Page text" };
const PICK: Words = {
  zh: "点选页面上的一段，在这里核对原文和译文。",
  en: "Select a paragraph on the page to compare it with its translation.",
};
const PAGE: Words<(page: number) => string> = {
  zh: (page) => `第 ${page} 页`,
  en: (page) => `Page ${page}`,
};

export type ComparisonPanel = {
  paired: boolean;
  paragraph?: Paragraph;
  sentence?: SentencePair;
  index: number;
  count: number;
  // Only an explicit press on the paper should bring this tool to the front.
  request?: object;
  step: (delta: number) => void;
  select: (sentence: SentencePair | undefined) => void;
};

type Layout = {
  focused: boolean;
  focus: (value: boolean) => void;
  original: boolean;
  showOriginal: (value: boolean) => void;
  publish: (panel: ComparisonPanel | undefined) => void;
};

const LayoutContext = createContext<Layout | undefined>(undefined);
const PanelContext = createContext<ComparisonPanel | undefined>(undefined);

export function useComparisonLayout(): Layout {
  const layout = useContext(LayoutContext);
  if (!layout) {
    throw new Error("Missing PDF comparison provider");
  }
  return layout;
}

export function useComparisonPanel(): ComparisonPanel | undefined {
  return useContext(PanelContext);
}

// The reader and its existing tools share this state. No pane is unmounted on
// entering focus, and changing the layout never writes a sidebar preference.
export function ComparisonProvider({ children }: { children: ReactNode }) {
  const [panel, publish] = useState<ComparisonPanel>();
  const [focused, focus] = useState(false);
  const [original, showOriginal] = useState(false);
  const single = useOneColumn();
  const active = panel !== undefined;
  useLayoutEffect(() => {
    if (!active || single) {
      focus(false);
    }
  }, [active, single]);
  const layout = useMemo(
    () => ({ focused: focused && !single, focus, original, showOriginal, publish }),
    [focused, original, single],
  );
  return (
    <LayoutContext value={layout}>
      <PanelContext value={panel}>{children}</PanelContext>
    </LayoutContext>
  );
}

export function FocusControl() {
  const say = useWords();
  const { focused, focus } = useComparisonLayout();
  const panel = useComparisonPanel();
  const single = useOneColumn();
  useLayoutEffect(() => {
    if (!focused) {
      return;
    }
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented && !event.isComposing) {
        focus(false);
      }
    };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [focused, focus]);
  if (!panel || single) {
    return null;
  }
  return (
    <>
      {focused && <ParagraphSteps panel={panel} />}
      <button
        className="bare comparison-focus"
        aria-pressed={focused}
        onClick={() => focus(!focused)}
      >
        {say(focused ? EXIT : FOCUS)}
      </button>
    </>
  );
}

function ParagraphSteps({ panel }: { panel: ComparisonPanel }) {
  const say = useWords();
  const { index, count, step } = panel;
  return (
    <div className="paragraph-steps">
      <button className="bare" disabled={index <= 0} onClick={() => step(-1)}>
        {say(PREVIOUS)}
      </button>
      <span aria-live="polite">{index < 0 ? "–" : index + 1} / {count}</span>
      <button className="bare" disabled={index >= count - 1} onClick={() => step(1)}>
        {say(NEXT)}
      </button>
    </div>
  );
}

function ParagraphText({ panel, paragraph }: { panel: ComparisonPanel; paragraph: Paragraph }) {
  const say = useWords();
  const source = useRef<HTMLDivElement>(null);
  const translation = useRef<HTMLDivElement>(null);
  const { sentence } = panel;
  useLayoutEffect(() => {
    if (!sentence || !source.current || !translation.current) {
      return;
    }
    // At half height the two texts scroll independently. Keep both sides of
    // the chosen sentence on screen, including after dragging the handle.
    const left = source.current;
    const right = translation.current;
    const ranges = [
      ...sentenceRange(left, sentence.source),
      ...sentenceRange(right, sentence.translation),
    ];
    const follow = () => {
      ranges.forEach((range, index) => {
        const words = index === 0 ? left : right;
        if (words.scrollHeight <= words.clientHeight || !words.clientHeight) {
          return;
        }
        const at = range.getBoundingClientRect();
        const room = words.getBoundingClientRect();
        if (at.top < room.top || at.bottom > room.bottom) {
          words.scrollTop += at.top - room.top - Math.max(0, (room.height - at.height) / 2);
        }
      });
    };
    const resize = new ResizeObserver(follow);
    resize.observe(left);
    resize.observe(right);
    follow();
    const remove = lightSentences("panel-sentence", ranges);
    return () => {
      resize.disconnect();
      remove();
    };
  }, [paragraph, sentence]);

  function check(event: MouseEvent<HTMLElement>, language: "source" | "translation") {
    if (
      event.detail > 1 ||
      !getSelection()?.isCollapsed ||
      (event.target instanceof Element && event.target.closest("a"))
    ) {
      return;
    }
    const at = characterUnder(event.currentTarget, event.clientX, event.clientY);
    panel.select(sentenceAt(paragraph, language, at));
  }
  return (
    <div className="paragraph-text">
      <section>
        <h3>{say(SETTING_NAMES.source)}</h3>
        <div dir="auto" ref={source} onClick={(event) => check(event, "source")}>
          <MarkedText {...paragraph.source} />
        </div>
      </section>
      <section>
        <h3>{say(SETTING_NAMES.translation)}</h3>
        <div dir="auto" ref={translation} onClick={(event) => check(event, "translation")}>
          <MarkedText {...paragraph.translation} />
        </div>
      </section>
    </div>
  );
}

export function ParagraphPanel({ panel }: { panel: ComparisonPanel }) {
  const say = useWords();
  const { original, showOriginal } = useComparisonLayout();
  const { paragraph } = panel;
  return (
    <div className="paragraph-panel">
      <div className="paragraph-head">
        <span>{say(PAPER)}</span>
        <div className="seg">
          {(["source", "translation"] as const).map((language) => (
            <button
              key={language}
              aria-pressed={original === (language === "source")}
              onClick={() => showOriginal(language === "source")}
            >
              {say(SETTING_NAMES[language])}
            </button>
          ))}
        </div>
        {paragraph && <span>{say(PAGE)(paragraph.page + 1)}</span>}
      </div>
      {paragraph ? (
        <ParagraphText key={paragraph.number} panel={panel} paragraph={paragraph} />
      ) : (
        <p className="status">{say(PICK)}</p>
      )}
      <ParagraphSteps panel={panel} />
    </div>
  );
}
