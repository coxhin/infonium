import { useEffect, useRef, type MouseEvent } from "react";
import type { Anchors, ItemEntry } from "./client";
import { itemLink, revisionLink } from "./links";
import { MediaTag } from "./mediaicon";
import { textOf, type Linked, type Ready } from "./notekeeping";
import { ITEM_MEDIA_NAMES } from "./sidebarselection";
import { useWords, type Words } from "./words";
import "./heard.css";
import "./notesources.css";

// The sources a note cites, beside it in the notes space: each item its passages lie in, with its
// kind, its title and the way to open it in the reading space, and under it the passages. A
// passage is looked at here first, marked as the citation in the note is pressed, and the item is
// opened at it from here.

// One passage the note cites, under the ids its citations name it by: a passage cited twice is
// one here.
export type CitedPassage = { ids: string[]; linked: Linked };

// An item the note cites, with its passages in the order the note first cites them.
export type CitedItem = { itemId: string; title: string; passages: CitedPassage[] };

// Where the reading space opens a passage: the item at the place it stands now, or the revision
// it was cited in where the item has lost it.
export type Opening = { itemId: string; anchors: Anchors; link: string };

const NOTHING_CITED: Words = {
  zh: "这篇笔记还没有引用原文。阅读时把摘要、对话或高亮记到笔记，或从「高亮」插入一条。",
  en: "This note cites no source yet. Add a digest, an answer or a highlight to it while reading, or insert one from Highlights.",
};
const OPEN: Words = { zh: "打开", en: "Open" };
const OPEN_ITEM: Words<(title: string) => string> = {
  zh: (title) => `在阅读空间打开《${title}》`,
  en: (title) => `Open “${title}” in the reading space`,
};
const MOVED: Words = {
  zh: "原文后来略有改动，这里是现在的字句",
  en: "The source changed a little since; these are its words now",
};
const LOST: Words<(revision: number) => string> = {
  zh: (revision) => `现在的版本里找不到这段，打开时看第 ${revision} 版`,
  en: (revision) => `Not in the current revision; opens Revision ${revision}`,
};
const PASSAGES_OF: Words<(title: string) => string> = {
  zh: (title) => `引自《${title}》的段落`,
  en: (title) => `Passages cited from “${title}”`,
};
// Between the blocks a passage runs through.
const BLOCKS_APART = " … ";

// The items the text of a note cites, each with its passages, in the order the text first cites
// them; a passage the service refused is no citation.
export function citedItems(ready: Ready): CitedItem[] {
  const items = new Map<string, CitedItem>();
  for (const { id } of textOf(ready).passages) {
    const linked = ready.linked.get(id);
    if (linked === undefined || ready.refused.has(id)) {
      continue;
    }
    const item = items.get(linked.itemId) ?? {
      itemId: linked.itemId,
      title: linked.title,
      passages: [],
    };
    items.set(linked.itemId, item);
    const passage = JSON.stringify(linked.passage);
    const same = item.passages.find((held) => JSON.stringify(held.linked.passage) === passage);
    if (same === undefined) {
      item.passages.push({ ids: [id], linked });
    } else {
      same.ids.push(id);
    }
  }
  return [...items.values()];
}

function openingOf(linked: Linked): Opening {
  const { whereabouts, itemId } = linked;
  return {
    itemId,
    anchors: whereabouts.anchors,
    link:
      whereabouts.kind === "lost" ? revisionLink(itemId, whereabouts.revision) : itemLink(itemId),
  };
}

// Where an item is opened: at the passage pressed, where it is one of the item's, else at the
// first of its passages the item holds now, else at its first.
function itemOpening(item: CitedItem, pressed: string | undefined): Opening | undefined {
  const chosen =
    item.passages.find((passage) => pressed !== undefined && passage.ids.includes(pressed)) ??
    item.passages.find((passage) => passage.linked.whereabouts.kind === "found") ??
    item.passages[0];
  return chosen === undefined ? undefined : openingOf(chosen.linked);
}

// A press that opens a link as the page's own, not in another tab or window.
function isPlainPress(event: MouseEvent): boolean {
  return (
    event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
  );
}

function Passage({
  passage,
  pressed,
  onPress,
}: {
  passage: CitedPassage;
  pressed: boolean;
  onPress: () => void;
}) {
  const say = useWords();
  const entry = useRef<HTMLLIElement>(null);
  const { whereabouts } = passage.linked;
  // A passage pressed in the note is brought into view here.
  useEffect(() => {
    if (pressed) {
      entry.current?.scrollIntoView({ block: "nearest" });
    }
  }, [pressed]);
  return (
    <li ref={entry} data-standing={whereabouts.kind === "lost" ? "lost" : "found"}>
      <button className="cited-passage" dir="auto" aria-pressed={pressed} onClick={onPress}>
        {whereabouts.anchors.map((anchor) => anchor.quote).join(BLOCKS_APART)}
      </button>
      {whereabouts.kind === "found" && !whereabouts.exact && (
        <p className="cited-standing">{say(MOVED)}</p>
      )}
      {whereabouts.kind === "lost" && (
        <p className="cited-standing">{say(LOST)(whereabouts.revision)}</p>
      )}
    </li>
  );
}

// The 引用的来源 tab: the note's sources, or that it cites none. A press on a passage marks it, as
// a press on its citation in the note does, and again unmarks it; 打开 ↗ opens its item in the
// reading space at the passage marked, or at its first.
export function CitedSources({
  items,
  entries,
  pressed,
  onPress,
  onOpen,
}: {
  items: CitedItem[];
  entries: ItemEntry[] | undefined;
  pressed: string | undefined;
  onPress: (passageId: string | undefined) => void;
  onOpen: (opening: Opening) => void;
}) {
  const say = useWords();
  if (items.length === 0) {
    return <p className="status cited-none">{say(NOTHING_CITED)}</p>;
  }
  return (
    <div className="cited">
      {items.map((item) => {
        const media = entries?.find((entry) => entry.id === item.itemId)?.media ?? null;
        const opening = itemOpening(item, pressed);
        return (
          <section key={item.itemId} className="cited-item">
            <header>
              {media !== null && (
                <span className="cited-kind" title={say(ITEM_MEDIA_NAMES[media])}>
                  <MediaTag media={media} />
                  <span className="heard">{say(ITEM_MEDIA_NAMES[media])}</span>
                </span>
              )}
              <h3 dir="auto">{item.title}</h3>
              {opening !== undefined && (
                <a
                  className="cited-open"
                  href={opening.link}
                  aria-label={say(OPEN_ITEM)(item.title)}
                  onClick={(event) => {
                    if (isPlainPress(event)) {
                      event.preventDefault();
                      onOpen(opening);
                    }
                  }}
                >
                  {say(OPEN)} <span aria-hidden="true">↗</span>
                </a>
              )}
            </header>
            <ul aria-label={say(PASSAGES_OF)(item.title)}>
              {item.passages.map((passage) => {
                const isPressed = pressed !== undefined && passage.ids.includes(pressed);
                return (
                  <Passage
                    key={passage.ids[0]}
                    passage={passage}
                    pressed={isPressed}
                    onPress={() => onPress(isPressed ? undefined : passage.ids[0])}
                  />
                );
              })}
            </ul>
          </section>
        );
      })}
    </div>
  );
}
