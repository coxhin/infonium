import { useEditorState, type Editor } from "@tiptap/react";
import { useState, type KeyboardEvent, type Ref } from "react";
import { useWords, type Say, type Words } from "./words";

// The controls above a note's text: each kind of text by a press, with its keys and the
// Markdown that makes it named in its title.

export const MOD = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl";

type Control = {
  name: Words;
  glyph: string;
  keys: string | undefined;
  typed: Words | undefined;
  run: (editor: Editor) => boolean;
  active: ((editor: Editor) => boolean) | undefined;
};

// Markdown that holds no words, typed the same in either language.
function marksAlone(typed: string): Words {
  return { zh: typed, en: typed };
}

const SINK: Control = {
  name: { zh: "缩进一层", en: "Indent" },
  glyph: "⇥",
  keys: "Tab",
  typed: undefined,
  run: (editor) => editor.chain().focus().sinkListItem("listItem").run(),
  active: undefined,
};
const LIFT: Control = {
  name: { zh: "退出一层", en: "Unindent" },
  glyph: "⇤",
  keys: "Shift+Tab",
  typed: undefined,
  run: (editor) => editor.chain().focus().liftListItem("listItem").run(),
  active: undefined,
};

const CONTROLS: Control[] = [
  {
    name: { zh: "一级标题", en: "Heading 1" },
    glyph: "H1",
    keys: `${MOD}+Alt+1`,
    typed: marksAlone("# "),
    run: (editor) => editor.chain().focus().toggleHeading({ level: 1 }).run(),
    active: (editor) => editor.isActive("heading", { level: 1 }),
  },
  {
    name: { zh: "二级标题", en: "Heading 2" },
    glyph: "H2",
    keys: `${MOD}+Alt+2`,
    typed: marksAlone("## "),
    run: (editor) => editor.chain().focus().toggleHeading({ level: 2 }).run(),
    active: (editor) => editor.isActive("heading", { level: 2 }),
  },
  {
    name: { zh: "三级标题", en: "Heading 3" },
    glyph: "H3",
    keys: `${MOD}+Alt+3`,
    typed: marksAlone("### "),
    run: (editor) => editor.chain().focus().toggleHeading({ level: 3 }).run(),
    active: (editor) => editor.isActive("heading", { level: 3 }),
  },
  {
    name: { zh: "加粗", en: "Bold" },
    glyph: "B",
    keys: `${MOD}+B`,
    typed: { zh: "**文字**", en: "**text**" },
    run: (editor) => editor.chain().focus().toggleBold().run(),
    active: (editor) => editor.isActive("bold"),
  },
  {
    name: { zh: "斜体", en: "Italic" },
    glyph: "I",
    keys: `${MOD}+I`,
    typed: { zh: "*文字*", en: "*text*" },
    run: (editor) => editor.chain().focus().toggleItalic().run(),
    active: (editor) => editor.isActive("italic"),
  },
  {
    name: { zh: "删除线", en: "Strikethrough" },
    glyph: "S",
    keys: `${MOD}+Shift+S`,
    typed: { zh: "~~文字~~", en: "~~text~~" },
    run: (editor) => editor.chain().focus().toggleStrike().run(),
    active: (editor) => editor.isActive("strike"),
  },
  {
    name: { zh: "行内代码", en: "Inline code" },
    glyph: "`",
    keys: `${MOD}+E`,
    typed: { zh: "`文字`", en: "`text`" },
    run: (editor) => editor.chain().focus().toggleCode().run(),
    active: (editor) => editor.isActive("code"),
  },
  {
    name: { zh: "无序列表", en: "Bulleted list" },
    glyph: "•",
    keys: `${MOD}+Shift+8`,
    typed: marksAlone("- "),
    run: (editor) => editor.chain().focus().toggleBulletList().run(),
    active: (editor) => editor.isActive("bulletList"),
  },
  {
    name: { zh: "有序列表", en: "Numbered list" },
    glyph: "1.",
    keys: `${MOD}+Shift+7`,
    typed: marksAlone("1. "),
    run: (editor) => editor.chain().focus().toggleOrderedList().run(),
    active: (editor) => editor.isActive("orderedList"),
  },
  SINK,
  LIFT,
  {
    name: { zh: "引用", en: "Quote" },
    glyph: "❝",
    keys: `${MOD}+Shift+B`,
    typed: marksAlone("> "),
    run: (editor) => editor.chain().focus().toggleBlockquote().run(),
    active: (editor) => editor.isActive("blockquote"),
  },
  {
    name: { zh: "代码块", en: "Code block" },
    glyph: "{ }",
    keys: `${MOD}+Alt+C`,
    typed: marksAlone("``` "),
    run: (editor) => editor.chain().focus().toggleCodeBlock().run(),
    active: (editor) => editor.isActive("codeBlock"),
  },
  {
    name: { zh: "分隔线", en: "Divider" },
    glyph: "—",
    keys: undefined,
    typed: marksAlone("---"),
    run: (editor) => editor.chain().focus().setHorizontalRule().run(),
    active: undefined,
  },
];

// The link's control, which is drawn apart from the others.
const LINK = "link";
// The control the keyboard's Tab stops at.
type Stop = Control | typeof LINK;

const LINK_NAME: Words = { zh: "链接", en: "Link" };
const LINK_TITLE: Words<(mod: string) => string> = {
  zh: (mod) => `链接（按 ${mod}+K，或输入 [文字](网址)）`,
  en: (mod) => `Link (${mod}+K, or type [text](address))`,
};
const FORMATTING: Words = { zh: "格式", en: "Formatting" };
// A control's title: its name, with the keys that do what it does and the Markdown that makes it.
const CONTROL_TITLE: Words<
  (name: string, keys: string | undefined, typed: string | undefined) => string
> = {
  zh: (name, keys, typed) => {
    const ways = [
      keys === undefined ? undefined : `按 ${keys}`,
      typed === undefined ? undefined : `或输入 ${typed}`,
    ].filter((way) => way !== undefined);
    return ways.length === 0 ? name : `${name}（${ways.join("，")}）`;
  },
  en: (name, keys, typed) => {
    const ways = [keys, typed === undefined ? undefined : `type ${typed}`].filter(
      (way) => way !== undefined,
    );
    return ways.length === 0 ? name : `${name} (${ways.join(", or ")})`;
  },
};

const ROVING_KEYS: Record<string, ((at: number, count: number) => number) | undefined> = {
  ArrowRight: (at, count) => (at + 1) % count,
  ArrowLeft: (at, count) => (at - 1 + count) % count,
  Home: () => 0,
  End: (_, count) => count - 1,
};

// The toolbar is one stop of the keyboard's Tab; the arrows, Home and End move within it.
function rove(event: KeyboardEvent<HTMLDivElement>) {
  const move = ROVING_KEYS[event.key];
  if (move === undefined) {
    return;
  }
  const buttons = [
    ...event.currentTarget.querySelectorAll<HTMLButtonElement>("button:not(:disabled)"),
  ];
  const at = buttons.findIndex((button) => button === document.activeElement);
  buttons[move(Math.max(at, 0), buttons.length)]?.focus();
  event.preventDefault();
}

function controlTitle(control: Control, say: Say): string {
  const typed = control.typed === undefined ? undefined : say(control.typed);
  return say(CONTROL_TITLE)(say(control.name), control.keys, typed);
}

function keyNames(keys: string | undefined): string | undefined {
  return keys?.replace("⌘", "Meta").replace("Ctrl", "Control");
}

export function NoteTools({
  editor,
  linking,
  onLink,
  ref,
}: {
  editor: Editor;
  linking: boolean;
  onLink: () => void;
  ref: Ref<HTMLDivElement>;
}) {
  const say = useWords();
  const [toolAt, setToolAt] = useState<Stop>(CONTROLS[0] ?? LINK);
  const active = useEditorState({
    editor,
    selector: ({ editor: shown }) => ({
      controls: CONTROLS.map((control) => control.active?.(shown)),
      sinkable: shown.can().sinkListItem("listItem"),
      liftable: shown.can().liftListItem("listItem"),
    }),
  });

  function disabled(tool: Stop): boolean {
    return (tool === SINK && !active.sinkable) || (tool === LIFT && !active.liftable);
  }
  // The control the keyboard's Tab stops at: the one last focused, while it can be used.
  const stop = disabled(toolAt) ? CONTROLS[0] : toolAt;

  return (
    <div
      className="note-tools"
      role="toolbar"
      aria-label={say(FORMATTING)}
      ref={ref}
      onKeyDown={rove}
    >
      {CONTROLS.map((control, index) => (
        <button
          key={control.glyph}
          className="icon"
          aria-label={say(control.name)}
          title={controlTitle(control, say)}
          aria-keyshortcuts={keyNames(control.keys)}
          aria-pressed={control.active === undefined ? undefined : active.controls[index]}
          disabled={disabled(control)}
          tabIndex={control === stop ? 0 : -1}
          onFocus={() => setToolAt(control)}
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => control.run(editor)}
        >
          {control.glyph}
        </button>
      ))}
      <button
        className="icon"
        aria-label={say(LINK_NAME)}
        title={say(LINK_TITLE)(MOD)}
        aria-keyshortcuts={keyNames(`${MOD}+K`)}
        aria-pressed={linking}
        tabIndex={stop === LINK ? 0 : -1}
        onFocus={() => setToolAt(LINK)}
        onMouseDown={(event) => event.preventDefault()}
        onClick={onLink}
      >
        {say(LINK_NAME)}
      </button>
    </div>
  );
}
