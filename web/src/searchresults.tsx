import type { MouseEvent, ReactNode } from "react";
import type { Found, FoundItem, FoundNote, MarkedText, Sought } from "./client";
import { originLabel } from "./entry";
import { itemLink, noteLink } from "./links";
import { noteName } from "./notelist";
import { ITEM_MEDIA_NAMES } from "./sidebarselection";
import { Moment, toldDay } from "./when";
import { useWords, type Say, type Words } from "./words";

// What the panel of a search shows of each item and note found, a row each, which the search's
// box marks by the arrow keys and opens by Enter, or a press opens; and the chips that choose
// whether items, notes or both are shown, each with how many were found.

export const SOUGHT_NAMES: Record<Sought, Words> = {
  all: { zh: "全部", en: "All" },
  items: { zh: "来源", en: "Sources" },
  notes: { zh: "笔记", en: "Notes" },
};
export const SOUGHT_KINDS = Object.keys(SOUGHT_NAMES) as Sought[];
const SECTION_NAMES: Record<Found["kind"], Words> = {
  item: SOUGHT_NAMES.items,
  note: SOUGHT_NAMES.notes,
};
const NOTE_TAG: Words = { zh: "笔记", en: "Note" };
const NO_MEDIA: Words = { zh: "来源", en: "Source" };
const IN_TRANSLATION: Words = { zh: "译文", en: "Translation" };
const CITES: Words<(count: number) => string> = {
  zh: (count) => `引用 ${count} 篇`,
  en: (count) => (count === 1 ? "Cites 1 source" : `Cites ${count} sources`),
};
const APART = " · ";

// The id of the row of a found item or note, for the box to name the row it marks.
export function rowId(panelId: string, found: Found): string {
  return `${panelId}-${found.kind}-${found.id}`;
}

export function linkOf(found: Found): string {
  return found.kind === "item" ? itemLink(found.id) : noteLink(found.id);
}

// Whether a press on a link is the plain one that follows it in the page, and not one that opens
// it elsewhere, as in a new tab.
function followedHere(event: MouseEvent): boolean {
  return (
    event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
  );
}

// A text with the words of the query marked in it. The places are counted in code points.
function Marked({ text }: { text: MarkedText }) {
  const characters = [...text.text];
  const pieces: ReactNode[] = [];
  let at = 0;
  for (const found of text.found) {
    pieces.push(characters.slice(at, found.start).join(""));
    pieces.push(<mark key={found.start}>{characters.slice(found.start, found.end).join("")}</mark>);
    at = found.end;
  }
  pieces.push(characters.slice(at).join(""));
  return <>{pieces}</>;
}

// What an item is told by: the subscription that brought it, by its title while it has one, or
// where it came from.
function sourceOf(found: FoundItem, subscriptionTitles: ReadonlyMap<string, string>): string {
  const origin = found.origin;
  return origin.kind === "subscribed"
    ? (subscriptionTitles.get(origin.subscription) ?? originLabel(origin))
    : originLabel(origin);
}

function ItemRowText({
  found,
  subscriptionTitles,
  now,
  say,
}: {
  found: FoundItem;
  subscriptionTitles: ReadonlyMap<string, string>;
  now: Date;
  say: Say;
}) {
  const passage = found.passage;
  return (
    <>
      <span className="found-tag">
        {say(found.media === null ? NO_MEDIA : ITEM_MEDIA_NAMES[found.media])}
      </span>
      <span className="found-title" dir="auto">
        <Marked text={found.title} />
      </span>
      {passage !== null && (
        <span className="found-words" dir="auto">
          <Marked text={passage.words} />
        </span>
      )}
      <small className="found-told">
        <span dir="auto">{sourceOf(found, subscriptionTitles)}</span>
        {APART}
        <Moment at={found.added} told={toldDay(found.added, now, say)} />
        {passage !== null && passage.translation !== null && (
          <>
            {APART}
            {say(IN_TRANSLATION)}
          </>
        )}
      </small>
    </>
  );
}

function NoteRowText({ found, now, say }: { found: FoundNote; now: Date; say: Say }) {
  return (
    <>
      <span className="found-tag">{say(NOTE_TAG)}</span>
      <span className="found-title" dir="auto">
        {found.title.text.trim() === "" ? (
          noteName("", found.opening, say)
        ) : (
          <Marked text={found.title} />
        )}
      </span>
      {found.sentence !== null && (
        <span className="found-words" dir="auto">
          <Marked text={found.sentence} />
        </span>
      )}
      <small className="found-told">
        {say(CITES)(found.cites)}
        {APART}
        <Moment at={found.changed} told={toldDay(found.changed, now, say)} />
      </small>
    </>
  );
}

// The rows of what was found, the items under one heading and the notes under another, each in
// the order the search ranked them. The row the box marks is washed; the pointer moving over a
// row marks it.
export function FoundRows({
  panelId,
  rows,
  marked,
  subscriptionTitles,
  now,
  onMark,
  onOpen,
}: {
  panelId: string;
  rows: readonly Found[];
  marked: number;
  subscriptionTitles: ReadonlyMap<string, string>;
  now: Date;
  onMark: (index: number) => void;
  onOpen: (found: Found) => void;
}) {
  const say = useWords();
  const sections = (["item", "note"] as const)
    .map((kind) => ({
      kind,
      rows: rows.flatMap((found, index) => (found.kind === kind ? [{ found, index }] : [])),
    }))
    .filter((section) => section.rows.length > 0);
  return (
    <>
      {sections.map((section) => (
        <div
          key={section.kind}
          role="group"
          className="found-section"
          aria-labelledby={`${panelId}-${section.kind}s`}
        >
          <p id={`${panelId}-${section.kind}s`} className="found-heading" role="presentation">
            {say(SECTION_NAMES[section.kind])}
          </p>
          {section.rows.map(({ found, index }) => (
            <a
              key={rowId(panelId, found)}
              id={rowId(panelId, found)}
              className="found-row"
              role="option"
              aria-selected={index === marked}
              href={linkOf(found)}
              tabIndex={-1}
              onPointerMove={() => index !== marked && onMark(index)}
              onClick={(event) => {
                if (followedHere(event)) {
                  event.preventDefault();
                  onOpen(found);
                }
              }}
            >
              {found.kind === "item" ? (
                <ItemRowText
                  found={found}
                  subscriptionTitles={subscriptionTitles}
                  now={now}
                  say={say}
                />
              ) : (
                <NoteRowText found={found} now={now} say={say} />
              )}
            </a>
          ))}
        </div>
      ))}
    </>
  );
}

// The rows in the order the panel shows them: the items first, then the notes.
export function shownOrder(found: readonly Found[]): Found[] {
  return [
    ...found.filter((each) => each.kind === "item"),
    ...found.filter((each) => each.kind === "note"),
  ];
}
