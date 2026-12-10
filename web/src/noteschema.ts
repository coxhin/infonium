import { Link } from "@tiptap/extension-link";
import { OrderedList, TaskItem, TaskList } from "@tiptap/extension-list";
import { Paragraph } from "@tiptap/extension-paragraph";
import { Markdown } from "@tiptap/markdown";
import { DOMSerializer, Fragment, Slice, type Node as ProseNode } from "@tiptap/pm/model";
import { NodeSelection, Plugin, PluginKey, type EditorState } from "@tiptap/pm/state";
import { Decoration, DecorationSet } from "@tiptap/pm/view";
import {
  Extension,
  Node,
  mergeAttributes,
  type AnyExtension,
  type Editor,
  type MarkdownToken,
} from "@tiptap/react";
import { StarterKit } from "@tiptap/starter-kit";
import { PASSAGE_LINK } from "./client";
import {
  addressPieces,
  addressTarget,
  inlineText,
  isWebAddress,
  paragraphLine,
  passageLink,
} from "./notemarkdown";
import type { Words } from "./words";

// What a note is written in: the editor's kinds of text, read from Markdown and written back to
// it, and the links that lead to the note's passages, drawn as chips.

export const PASSAGE_NODE = "passageLink";
const CARRIED_ATTRIBUTE = "data-carried";
const FOOTNOTE_DEFINITION = /^ {0,3}\[\^[^\]]+\]:/m;
// What a link opens in, and what it tells the site it opens, whatever the HTML it came in said.
const LINK_TARGET = "_blank";
const LINK_REL = "noreferrer noopener";
// How a link written as such opens: [words](address) or <address>; a link that starts
// otherwise is an address Markdown linked by itself.
const LINK_OPENINGS: ReadonlySet<string> = new Set(["[", "<"]);
// Markdown's escapes, of a mark of ASCII punctuation, and a backslash at the end that is not
// itself escaped.
const ESCAPE = /\\([!-/:-@[-`{-~])/g;
const CUT_ESCAPE = /(?<!\\)((?:\\\\)*)\\$/;
// The kinds of Markdown the editor cannot hold, by the name of their token, as a sentence names
// them.
const UNHELD_KINDS: Record<string, Words | undefined> = {
  table: { zh: "表格", en: "tables" },
  image: { zh: "图片", en: "pictures" },
  html: { zh: "HTML", en: "HTML" },
};
const FOOTNOTES: Words = { zh: "脚注", en: "footnotes" };

// How a passage link is drawn: as a chip of a passage the note holds, with what it is called
// and where it stands now, or of one whose item was deleted for good, which leads nowhere, with
// what it says after its words, the revision a lost passage opens in or that its source is
// deleted; a link that names no passage of the note is drawn as its words.
export type ChipLook = {
  title: string;
  standing: "found" | "moved" | "lost" | "deleted";
  revision: string | undefined;
  pressed: boolean;
};

// What the editor asks of the note around it: to show a passage, to open what the cursor is on,
// to give the keyboard back to the controls, and to ask for a link's address.
export type Hands = {
  press: (passageId: string) => void;
  openHere: () => boolean;
  leave: () => void;
  askLink: () => void;
  // The passage of a chip, as JSON, for the clipboard.
  carry: (passageId: string) => string | undefined;
  // The id a pasted chip goes under in this note, given the passage it carries.
  adopt: (passageId: string, carried: string | undefined) => string;
};

const chipsKey = new PluginKey<Chips>("passageChips");
type Chips = { looks: ReadonlyMap<string, ChipLook>; decorations: DecorationSet };

// The words of a link's text, without its marks.
function plainText(tokens: MarkdownToken[] | undefined): string {
  return (tokens ?? [])
    .map((token) => (token.tokens === undefined ? (token.text ?? "") : plainText(token.tokens)))
    .join("");
}

// A link of a note to one of its passages. It is one piece, written over, cut, copied and pasted
// as a character is; its words are kept as the Markdown they were written in.
const PassageLink = Node.create({
  name: PASSAGE_NODE,
  group: "inline",
  inline: true,
  atom: true,
  selectable: true,
  addAttributes() {
    return {
      id: {
        default: "",
        parseHTML: (element) => element.getAttribute("data-passage") ?? "",
        renderHTML: (attributes) => ({ "data-passage": attributes.id }),
      },
      // A chip pasted from the clipboard brings its words as text, never as Markdown.
      words: {
        default: "",
        parseHTML: (element) => inlineText(element.textContent ?? ""),
        rendered: false,
      },
      text: { default: "", parseHTML: (element) => element.textContent ?? "", rendered: false },
      // The passage itself, as JSON, which a chip carries on the clipboard only, so that it is
      // pasted into another note with its passage.
      carried: {
        default: null,
        parseHTML: (element) => element.getAttribute(CARRIED_ATTRIBUTE),
        rendered: false,
      },
    };
  },
  parseHTML() {
    return [{ tag: "span[data-passage]" }];
  },
  renderHTML({ node, HTMLAttributes }) {
    return [
      "span",
      mergeAttributes(HTMLAttributes, { class: "passage-link" }),
      String(node.attrs.text),
    ];
  },
  renderText({ node }) {
    return String(node.attrs.text);
  },
  renderMarkdown(node) {
    return passageLink(String(node.attrs?.words ?? ""), String(node.attrs?.id ?? ""));
  },
});

// The text of an address that Markdown linked by itself, as it was written. Markdown keeps the
// escapes inside such an address, and an escape that its end cuts in two leaves the backslash
// in it and the escaped mark after it.
function writtenAddress(linked: string): string {
  return linked.replace(CUT_ESCAPE, "$1").replace(ESCAPE, "$1");
}

const WebLink = Link.extend({
  parseMarkdown(token, helpers) {
    const bare = !LINK_OPENINGS.has(String(token.raw ?? "").charAt(0));
    // A link written to www. and more leads there by http, as one marked linked by itself does.
    const address = addressTarget(
      bare ? writtenAddress(String(token.href ?? "")) : String(token.href ?? ""),
    );
    if (address.startsWith(PASSAGE_LINK)) {
      return helpers.createNode(PASSAGE_NODE, {
        id: address.slice(PASSAGE_LINK.length),
        words: token.text ?? "",
        text: plainText(token.tokens),
      });
    }
    const words = bare ? writtenAddress(token.text ?? "") : undefined;
    const content = helpers.parseInline(
      words === undefined ? (token.tokens ?? []) : [{ type: "text", raw: words, text: words }],
    );
    if (!isWebAddress(address)) {
      return content;
    }
    if (words === undefined) {
      return helpers.applyMark("link", content, { href: address, title: token.title || null });
    }
    // marked links an address by itself further than infonium does, past a closing quotation
    // mark as printed or Chinese punctuation: what it linked is cut by infonium's own rule, as
    // when infonium writes it, so that it shows the same before and after it is written again.
    return addressPieces(words).flatMap(({ text, target }) => {
      const pieceContent = helpers.parseInline([{ type: "text", raw: text, text }]);
      return target === undefined
        ? pieceContent
        : pieceContent.map((node) => ({
            ...node,
            marks: [...(node.marks ?? []), { type: "link", attrs: { href: target, title: null } }],
          }));
    });
  },
  addAttributes() {
    return {
      ...this.parent?.(),
      href: {
        default: null,
        parseHTML: (element) => {
          const href = element.getAttribute("href");
          return href === null ? null : addressTarget(href);
        },
      },
      target: { default: LINK_TARGET, parseHTML: () => LINK_TARGET },
      rel: { default: LINK_REL, parseHTML: () => LINK_REL },
    };
  },
});

// TipTap reads an ordered list by a reader of its own that misplaces an ordered list nested in
// an item of a list without numbers; Markdown's own reading of lists places it.
const NumberedList = OrderedList.extend({
  markdownTokenizer: {
    name: "orderedList",
    level: "block",
    start: () => -1,
    tokenize: () => undefined,
  },
});

// TipTap writes a paragraph's text as it is, so a paragraph whose line starts as a heading, an
// item or a rule would come back as one.
const KeptParagraph = Paragraph.extend({
  renderMarkdown(node, helpers, context) {
    const written = this.parent?.(node, helpers, context) ?? "";
    return written.split("\n").map(paragraphLine).join("\n");
  },
});

function chipsIn(doc: ProseNode, looks: ReadonlyMap<string, ChipLook>): DecorationSet {
  const decorations: Decoration[] = [];
  doc.descendants((node, position) => {
    if (node.type.name !== PASSAGE_NODE) {
      return true;
    }
    const look = looks.get(String(node.attrs.id));
    decorations.push(
      Decoration.node(
        position,
        position + node.nodeSize,
        look === undefined
          ? { class: "unlinked" }
          : {
              class: "chip",
              title: look.title,
              "data-standing": look.standing,
              "data-revision": look.revision ?? "",
              "aria-pressed": String(look.pressed),
            },
      ),
    );
    return false;
  });
  return DecorationSet.create(doc, decorations);
}

// Pasted chips, each under the id the note holds its passage by: the note's own where it holds
// the very passage, a new one where it does not, which the note takes with the passage.
function adopted(content: Fragment, hands: Hands): Fragment {
  const nodes: ProseNode[] = [];
  content.forEach((node) => {
    if (node.type.name === PASSAGE_NODE) {
      const carried = node.attrs.carried as string | null;
      nodes.push(
        node.type.create({
          ...node.attrs,
          id: hands.adopt(String(node.attrs.id), carried || undefined),
          carried: null,
        }),
      );
    } else {
      nodes.push(node.isLeaf ? node : node.copy(adopted(node.content, hands)));
    }
  });
  return Fragment.from(nodes);
}

// Draws the passage links as chips, and shows a chip's passage when it is pressed.
const PassageChips = Extension.create<{ hands: Hands }>({
  name: "passageChips",
  addKeyboardShortcuts() {
    return {
      "Alt-Enter": () => this.options.hands.openHere(),
      "Mod-k": () => (this.options.hands.askLink(), true),
      Escape: () => (this.options.hands.leave(), true),
    };
  },
  addProseMirrorPlugins() {
    const { hands: held } = this.options;
    const { schema } = this.editor;
    const plain = DOMSerializer.fromSchema(schema);
    // A chip on the clipboard carries its passage, as no chip in the note does.
    const clipboard = new DOMSerializer(
      {
        ...plain.nodes,
        [PASSAGE_NODE]: (node) => {
          const element = document.createElement("span");
          element.setAttribute("data-passage", String(node.attrs.id));
          element.setAttribute(CARRIED_ATTRIBUTE, held.carry(String(node.attrs.id)) ?? "");
          element.textContent = String(node.attrs.text);
          return element;
        },
      },
      plain.marks,
    );
    return [
      new Plugin<Chips>({
        key: chipsKey,
        state: {
          init: (_, state) => ({ looks: new Map(), decorations: chipsIn(state.doc, new Map()) }),
          apply(transaction, chips, _, state) {
            const looks = (transaction.getMeta(chipsKey) as Chips["looks"] | undefined) ?? chips.looks;
            if (looks === chips.looks && !transaction.docChanged) {
              return chips;
            }
            return { looks, decorations: chipsIn(state.doc, looks) };
          },
        },
        props: {
          decorations: (state) => chipsKey.getState(state)?.decorations,
          clipboardSerializer: clipboard,
          transformPasted: (slice) =>
            new Slice(adopted(slice.content, held), slice.openStart, slice.openEnd),
          handleClickOn(_, __, node, ___, ____, direct) {
            if (!direct || node.type.name !== PASSAGE_NODE) {
              return false;
            }
            held.press(String(node.attrs.id));
            return true;
          },
        },
      }),
    ];
  },
});

export function noteExtensions(noteHands: Hands): AnyExtension[] {
  return [
    StarterKit.configure({
      link: false,
      orderedList: false,
      paragraph: false,
      underline: false,
    }),
    NumberedList,
    TaskList,
    TaskItem.configure({ nested: true }),
    KeptParagraph,
    WebLink.configure({
      openOnClick: false,
      autolink: true,
      linkOnPaste: true,
      markdownLinks: true,
      // An address typed as www. and more is linked as it is typed, by http, as marked's GFM rule
      // links it when the note is read (see WEB_ADDRESS in notemarkdown.ts). The link's address
      // is checked in that form too, and every href that reaches a link is turned into it, so
      // that no link leads to www. as a place in the app.
      defaultProtocol: "http",
      isAllowedUri: (address) => isWebAddress(addressTarget(address)),
      shouldAutoLink: (address) => isWebAddress(addressTarget(address)),
      HTMLAttributes: { target: LINK_TARGET, rel: LINK_REL, class: null },
    }),
    PassageLink,
    PassageChips.configure({ hands: noteHands }),
    Markdown,
  ];
}

// The note's text as Markdown. The empty paragraphs at its end are the editor's, kept there so
// that the cursor can reach past a last list, quotation or listing; they are not the note's.
export function markdownOf(editor: Editor): string {
  const content = [...(editor.getJSON().content ?? [])];
  while (content.at(-1)?.type === "paragraph" && (content.at(-1)?.content ?? []).length === 0) {
    content.pop();
  }
  return editor.markdown?.serialize({ type: "doc", content }) ?? editor.getMarkdown();
}

// What of a note's Markdown the editor cannot hold, which an edit turns into plain text or
// drops: tables, pictures and HTML.
export function unheld(editor: Editor, markdown: string): Words[] {
  const kinds = new Set<Words>();
  const visit = (tokens: MarkdownToken[]) => {
    for (const token of tokens) {
      const kind = UNHELD_KINDS[token.type ?? ""];
      if (kind !== undefined) {
        kinds.add(kind);
      }
      visit([...(token.tokens ?? []), ...((token.items as MarkdownToken[] | undefined) ?? [])]);
    }
  };
  visit((editor.markdown?.instance.lexer(markdown) ?? []) as MarkdownToken[]);
  // Markdown's reader here knows no footnotes; their definitions are read as plain text that
  // the editor drops.
  if (FOOTNOTE_DEFINITION.test(markdown)) {
    kinds.add(FOOTNOTES);
  }
  return [...kinds];
}

export function showChips(editor: Editor, looks: ReadonlyMap<string, ChipLook>): void {
  editor.view.dispatch(
    editor.state.tr.setMeta(chipsKey, looks).setMeta("addToHistory", false),
  );
}

// The passage link the cursor is on or beside, if any.
export function chipAt(state: EditorState): string | undefined {
  const { selection } = state;
  if (selection instanceof NodeSelection) {
    return selection.node.type.name === PASSAGE_NODE ? String(selection.node.attrs.id) : undefined;
  }
  if (!selection.empty) {
    return undefined;
  }
  const beside = [selection.$from.nodeBefore, selection.$from.nodeAfter].find(
    (node) => node?.type.name === PASSAGE_NODE,
  );
  return beside === undefined || beside === null ? undefined : String(beside.attrs.id);
}

// The ids of the passages the note links to, in the order of the note, each once.
export function linkedIds(doc: ProseNode): string[] {
  const ids = new Set<string>();
  doc.descendants((node) => {
    if (node.type.name === PASSAGE_NODE) {
      ids.add(String(node.attrs.id));
    }
    return true;
  });
  return [...ids];
}
