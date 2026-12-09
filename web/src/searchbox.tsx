import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FocusEvent,
  type MouseEvent,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import type { Found, Sought } from "./client";
import { RETRY } from "./commonwords";
import { openFoundItem, openFoundNote } from "./foundopening";
import { typeIn, useSearchAnswer, useTyped } from "./searchanswer";
import {
  onFieldKey,
  onPanelKey,
  SEARCH_KEY,
  useSearchAsked,
  type SearchKeyActions,
} from "./searchkeys";
import { FoundRows, rowId, shownOrder, SOUGHT_KINDS, SOUGHT_NAMES } from "./searchresults";
import { useNow } from "./when";
import { useWords, type Words } from "./words";
import "./heard.css";
import "./searchbox.css";

// The search of the library: a box at the head of the sidebar, the same in every space, and under
// it, over the space on show, a panel of what the words typed are found in, asked for as the
// reader pauses in typing (searchanswer.ts). The panel's chips choose the items, the notes or
// both; ↑ and ↓ mark a row, Enter opens it, as a press does, and Escape leaves the search, giving
// the keyboard back to where it was, with the space as it was (searchkeys.ts). What was typed and
// chosen is kept for the next search, whichever box it is made in.

const BOX: Words = { zh: "搜索", en: "Search" };
const WHAT_IS_SEARCHED: Words = {
  zh: "搜标题、正文、译文和笔记",
  en: "Titles, text, translations and notes",
};
const KINDS: Words = { zh: "显示哪些", en: "Show" };
const RESULTS: Words = { zh: "搜索结果", en: "Search results" };
const EMPTY_BOX: Words = {
  zh: "输入要找的词，来源的标题、正文、译文和笔记都会搜到。",
  en: "Type the words to look for in the titles, text and translations of sources, and in notes.",
};
const SEARCHING: Words = { zh: "正在搜索…", en: "Searching…" };
const NOTHING_FOUND: Record<Sought, Words<(query: string) => string>> = {
  all: {
    zh: (query) => `没有找到含有“${query}”的来源或笔记。`,
    en: (query) => `No source or note holds “${query}”.`,
  },
  items: {
    zh: (query) => `没有找到含有“${query}”的来源。`,
    en: (query) => `No source holds “${query}”.`,
  },
  notes: {
    zh: (query) => `没有找到含有“${query}”的笔记。`,
    en: (query) => `No note holds “${query}”.`,
  },
};
const BUILDING: Words = {
  zh: "文库的索引还在建立，有些来源和笔记暂时搜不到。",
  en: "The library's index is still being built: some sources and notes cannot be found yet.",
};
const FAILED: Words<(reason: string) => string> = {
  zh: (reason) => `搜索失败：${reason}`,
  en: (reason) => `The search failed: ${reason}`,
};
const MORE: Words = { zh: "显示更多", en: "Show more" };
const FOUND_HEARD: Words<(items: number, notes: number) => string> = {
  zh: (items, notes) => `找到 ${items} 个来源、${notes} 篇笔记`,
  en: (items, notes) =>
    `${items === 1 ? "1 source" : `${items} sources`} and ` +
    `${notes === 1 ? "1 note" : `${notes} notes`} found`,
};
const KEYS: Words<{ select: string; open: string; close: string }> = {
  zh: { select: "选择", open: "打开", close: "关闭" },
  en: { select: "Select", open: "Open", close: "Close" },
};

// How wide the panel is at most, how far it keeps from the window's edges, and how far it stands
// under the box, in pixels.
const WIDEST = 640;
const MARGIN = 8;
const GAP = 4;
// How many characters the service searches for at most.
const QUERY_CHARACTERS = 200;
// What Tab moves to in the panel, after the box.
const TABBABLE = 'button:not(:disabled), [tabindex]:not([tabindex="-1"])';

// Puts the panel under the box, from its left edge, as wide as the window has room for up to
// its widest, and no taller than the room under the box.
function placePanel(panel: HTMLElement, field: HTMLElement): void {
  const box = field.getBoundingClientRect();
  const width = Math.min(WIDEST, innerWidth - 2 * MARGIN);
  const left = Math.max(MARGIN, Math.min(box.left, innerWidth - MARGIN - width));
  const top = box.bottom + GAP;
  panel.style.left = `${left}px`;
  panel.style.top = `${top}px`;
  panel.style.width = `${width}px`;
  panel.style.maxHeight = `${Math.max(0, innerHeight - top - MARGIN)}px`;
}

function keyOf(found: Found): string {
  return `${found.kind}:${found.id}`;
}

export function SearchBox({
  subscriptionTitles,
  floating = false,
  opener,
  onOpened,
  onLeft,
}: {
  // What the subscriptions that brought items are called, by id.
  subscriptionTitles: ReadonlyMap<string, string>;
  // Drawn over the rail, for one search, it goes as the search is left, Escape among the ways,
  // even with the panel closed. A press on what opened it is not one outside it.
  floating?: boolean;
  opener?: RefObject<HTMLElement | null>;
  // Something found was opened.
  onOpened: () => void;
  // The search was left without opening anything.
  onLeft?: () => void;
}) {
  const say = useWords();
  const now = useNow();
  const panelId = useId();
  const listId = `${panelId}-list`;
  const box = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  // Where the keyboard was before the box took it, to be given back there.
  const cameFrom = useRef<Element | null>(null);
  const { query, sought } = useTyped();
  const [open, setOpen] = useState(false);
  const [composing, setComposing] = useState(false);
  const [markedKey, setMarkedKey] = useState<string>();
  // Enter was pressed before the words typed were answered: the row marked once they are opens.
  const [enterWaits, setEnterWaits] = useState(false);
  const words = query.trim();
  const { answer, answered, building, counts, retry, showMore } = useSearchAnswer(
    open,
    composing,
    words,
    sought,
  );
  const rows = answer.state === "ready" ? shownOrder(answer.found) : [];
  const markedAt = Math.max(
    0,
    rows.findIndex((found) => keyOf(found) === markedKey),
  );
  const marked = rows[markedAt];

  function takeKeyboard() {
    field.current?.focus();
    field.current?.select();
    setOpen(true);
  }

  useSearchAsked(takeKeyboard);

  useEffect(() => {
    if (!enterWaits) {
      return;
    }
    if (answered !== undefined || answer.state === "failed") {
      setEnterWaits(false);
    }
    if (answered !== undefined && marked !== undefined) {
      openFound(marked);
    }
  }, [enterWaits, answered, answer]);

  useLayoutEffect(() => {
    if (!open) {
      return undefined;
    }
    const place = () => {
      if (panel.current !== null && field.current !== null) {
        placePanel(panel.current, field.current);
      }
    };
    place();
    addEventListener("resize", place);
    return () => removeEventListener("resize", place);
  }, [open, answer]);

  // A press outside the box and the panel leaves the search where the press was.
  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const pressed = (event: PointerEvent) => {
      const target = event.target;
      const within =
        target instanceof Node &&
        (box.current?.contains(target) === true ||
          panel.current?.contains(target) === true ||
          opener?.current?.contains(target) === true);
      if (!within) {
        leave(false);
      }
    };
    addEventListener("pointerdown", pressed, true);
    return () => removeEventListener("pointerdown", pressed, true);
  }, [open, opener]);

  // The marked row is kept in view as the keys move the mark.
  useLayoutEffect(() => {
    if (open && marked !== undefined) {
      document.getElementById(rowId(panelId, marked))?.scrollIntoView({ block: "nearest" });
    }
  }, [markedAt, open]);

  function isWithin(element: EventTarget | null): boolean {
    return (
      element instanceof Node &&
      (box.current?.contains(element) === true || panel.current?.contains(element) === true)
    );
  }

  // The keyboard goes back where it was before the box took it, where that is still to be
  // reached; otherwise the box lets it go, but in the sidebar over the page, which it would leave
  // with nowhere to be.
  function giveBack() {
    const back = cameFrom.current;
    if (back instanceof HTMLElement && back.isConnected && back.closest("[inert]") === null) {
      back.focus({ preventScroll: true });
    } else if (field.current?.closest('[data-overlaid="true"]') === null) {
      field.current.blur();
    }
  }

  function leave(refocus: boolean) {
    setOpen(false);
    setEnterWaits(false);
    if (refocus) {
      giveBack();
    }
    onLeft?.();
  }

  function openFound(found: Found) {
    setOpen(false);
    field.current?.blur();
    onOpened();
    if (found.kind === "item") {
      openFoundItem(found);
    } else {
      openFoundNote(found);
    }
  }

  function move(step: number) {
    if (rows.length > 0) {
      const next = rows[(markedAt + step + rows.length) % rows.length];
      setMarkedKey(next === undefined ? undefined : keyOf(next));
    }
  }

  // Tab and Shift+Tab go round the box and the panel's presses while the panel is open.
  function tabbed(backwards: boolean) {
    const parts = [
      ...(field.current === null ? [] : [field.current]),
      ...(panel.current?.querySelectorAll<HTMLElement>(TABBABLE) ?? []),
    ];
    const at = parts.indexOf(document.activeElement as HTMLElement);
    parts[(at + (backwards ? -1 : 1) + parts.length) % parts.length]?.focus();
  }

  const keys: SearchKeyActions = {
    open,
    floating,
    openPanel: () => setOpen(true),
    move,
    openMarked: () => {
      if (answered !== undefined) {
        if (marked !== undefined) {
          openFound(marked);
        }
      } else if (words !== "") {
        setEnterWaits(true);
      }
    },
    leave: () => leave(true),
    tab: tabbed,
    toField: () => field.current?.focus(),
  };

  // A press of the panel's by the pointer leaves the keyboard in the box, for the reader to type
  // on and move the mark with.
  function keepKeyboard(event: MouseEvent) {
    event.preventDefault();
  }

  function onFieldFocus(event: FocusEvent<HTMLInputElement>) {
    if (!isWithin(event.relatedTarget)) {
      cameFrom.current = event.relatedTarget instanceof Element ? event.relatedTarget : null;
    }
  }

  // The keyboard taken elsewhere, by a part of the page that takes it, leaves the search.
  function onFocusOut(event: FocusEvent) {
    if (open && event.relatedTarget !== null && !isWithin(event.relatedTarget)) {
      leave(false);
    }
  }

  function choose(kind: Sought) {
    typeIn({ sought: kind });
    setMarkedKey(undefined);
  }

  const keyNames = say(KEYS);
  // What the panel says in place of rows: nothing typed, a failure, a first search under way,
  // nothing found. While a later search is under way the rows of the one before stay, and the
  // head says that it is, so that the panel does not flicker as the reader types.
  const told =
    words === "" ? (
      <p className="status search-said">{say(EMPTY_BOX)}</p>
    ) : answer.state === "failed" ? (
      <p className="status failed search-said" role="alert">
        {say(FAILED)(answer.reason)}
        <button type="button" onClick={retry}>
          {say(RETRY)}
        </button>
      </p>
    ) : answer.state === "none" ? (
      <p className="status search-said">{say(SEARCHING)}</p>
    ) : answered !== undefined && rows.length === 0 ? (
      <p className="status search-said">{say(NOTHING_FOUND[sought])(words)}</p>
    ) : undefined;
  const rowsShown = words !== "" && answer.state === "ready";

  // The panel is drawn over the page, out of the box's element but within its part of the app:
  // what happens in it, as the keyboard leaving it, is heard here as it is in the box.
  return (
    <div ref={box} className="search-box" onBlur={onFocusOut}>
      <input
        ref={field}
        type="search"
        role="combobox"
        aria-label={say(BOX)}
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        aria-autocomplete="list"
        aria-activedescendant={
          open && answered !== undefined && marked !== undefined
            ? rowId(panelId, marked)
            : undefined
        }
        placeholder={say(BOX)}
        autoComplete="off"
        spellCheck={false}
        maxLength={QUERY_CHARACTERS}
        value={query}
        onChange={(event) => {
          typeIn({ query: event.target.value });
          setMarkedKey(undefined);
          setEnterWaits(false);
          setOpen(true);
        }}
        onCompositionStart={() => setComposing(true)}
        onCompositionEnd={() => setComposing(false)}
        onFocus={onFieldFocus}
        onClick={() => setOpen(true)}
        onKeyDown={(event) => onFieldKey(event, keys)}
      />
      <kbd className="search-slash" aria-hidden="true">
        {SEARCH_KEY}
      </kbd>
      {open &&
        createPortal(
          <div
            ref={panel}
            className="popup search-results"
            data-opens="down"
            onKeyDown={(event) => onPanelKey(event, keys)}
          >
            <div className="search-head">
              <div className="search-kinds" role="group" aria-label={say(KINDS)}>
                {SOUGHT_KINDS.map((kind) => (
                  <button
                    key={kind}
                    type="button"
                    className="chip"
                    aria-pressed={kind === sought}
                    onMouseDown={keepKeyboard}
                    onClick={() => choose(kind)}
                  >
                    {say(SOUGHT_NAMES[kind])}
                    {counts !== undefined && (
                      <span className="search-count" data-old={counts.old}>
                        {counts.counted[kind]}
                      </span>
                    )}
                  </button>
                ))}
              </div>
              <p className="search-what">
                {say(rowsShown && answered === undefined ? SEARCHING : WHAT_IS_SEARCHED)}
              </p>
            </div>
            <div className="search-scroll">
              {building && <p className="status search-said">{say(BUILDING)}</p>}
              {told}
              <div
                id={listId}
                role="listbox"
                aria-label={say(RESULTS)}
                aria-busy={answered === undefined}
              >
                {rowsShown && (
                  <FoundRows
                    panelId={panelId}
                    rows={rows}
                    marked={markedAt}
                    subscriptionTitles={subscriptionTitles}
                    now={now}
                    onMark={(index) => {
                      const found = rows[index];
                      setMarkedKey(found === undefined ? undefined : keyOf(found));
                    }}
                    onOpen={openFound}
                  />
                )}
              </div>
              {answered?.findings.more === true && (
                <button
                  type="button"
                  className="quiet search-more"
                  onMouseDown={keepKeyboard}
                  onClick={() => {
                    showMore();
                    field.current?.focus();
                  }}
                >
                  {say(MORE)}
                </button>
              )}
            </div>
            <p className="search-keys" aria-hidden="true">
              <span>
                <kbd>↑</kbd> <kbd>↓</kbd> {keyNames.select}
              </span>
              <span>
                <kbd>Enter</kbd> {keyNames.open}
              </span>
              <span>
                <kbd>Esc</kbd> {keyNames.close}
              </span>
            </p>
            <p className="heard" aria-live="polite">
              {answered === undefined
                ? ""
                : say(FOUND_HEARD)(answered.findings.items, answered.findings.notes)}
            </p>
          </div>,
          document.body,
        )}
    </div>
  );
}
