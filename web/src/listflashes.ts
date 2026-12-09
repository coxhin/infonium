import { useCallback, useEffect, useRef } from "react";
import { askFlashes, isUnanswered, readFlashes, type Flash, type ItemFlash } from "./client";
import { LIST_INTERVAL_MS, useWatched } from "./loading";
import type { ListView } from "./remembered";

// The flashes of the items a list of the reading space shows, while it shows them in its flash
// view and the reading space is on show. A list reads how the flash of each of its rows stands
// as the view is chosen and as its rows change; while flashes of its rows wait in the queue or
// are being written, it reads those alone again every 1.5 seconds, and otherwise all of them
// every minute, so that a flash 自动写快讯 asked for, or one written in another window, shows
// without a reload. A 快讯 the column beside the reader writes shows in the lists as it is
// written and once it is; one the lists see written shows in the column at once.

export type Flashes = ReadonlyMap<string, Flash>;

const NONE: Flashes = new Map();

// A flash on its way: waiting in the queue, or being written.
export function isUnderway(flash: Flash | undefined): boolean {
  return flash?.kind === "queued" || flash?.kind === "writing";
}

// Whether a list should ask for the flash again: not written, or failed.
export function isMissing(flash: Flash | undefined): boolean {
  return flash?.kind === "unwritten" || flash?.kind === "failed";
}

// What the page tells the lists: that the column beside the reader began to write an item's
// 快讯, so that a row of the item that has none shows it being written; and that it ended, so
// that they read their rows' flashes again.
const begun = new Set<(itemId: string) => void>();
const changed = new Set<() => void>();
// What the lists tell the column beside the reader: that they saw an item's flash written, so
// that it shows the item's 快讯 if the item is open there.
const written = new Set<(itemId: string) => void>();

export function tellFlashBegun(itemId: string): void {
  begun.forEach((listener) => listener(itemId));
}

export function tellFlashesChanged(): void {
  changed.forEach((listener) => listener());
}

export function onFlashWritten(listener: (itemId: string) => void): () => void {
  written.add(listener);
  return () => written.delete(listener);
}

// The flashes on show with what the service told of some of them put in, each the same object
// as before where it says the same, so that a row is drawn again only where its own flash
// changed; the same map where none did. Of the items named, those it told nothing of are not
// read in, and have no flash.
function withTold(
  before: Flashes,
  told: readonly ItemFlash[],
  asked: readonly string[],
  shown: readonly string[],
): Flashes {
  const answered = new Map(told.map(({ item, flash }) => [item, flash]));
  const askedNow = new Set(asked);
  const after = new Map<string, Flash>();
  let same = before.size === shown.filter((id) => before.has(id)).length;
  for (const id of shown) {
    const old = before.get(id);
    const now = askedNow.has(id) ? answered.get(id) : old;
    const kept = old !== undefined && JSON.stringify(old) === JSON.stringify(now) ? old : now;
    if (kept !== old) {
      same = false;
    }
    if (kept !== undefined) {
      after.set(id, kept);
    }
  }
  return same ? before : after;
}

export type ListFlashes = {
  // The flash of each row's item, where the list knows it: none in the title view.
  flashes: Flashes;
  // Asks for the flashes of the items named, and shows how each stands once answered.
  ask: (itemIds: readonly string[]) => Promise<void>;
};

// The flashes of the items of the rows a list shows, read while the list shows flashes and the
// reading space is on show. Choosing the flash view reads them at once; showing the reading
// space again reads them as late as any of its lists, never at once.
export function useListFlashes(
  itemIds: readonly string[],
  view: ListView,
  resting: boolean,
): ListFlashes {
  const ids = useRef(itemIds);
  ids.current = itemIds;
  const shown = useRef<Flashes>(NONE);
  // Asked for each time all the rows' flashes are to be read again, and the last such asking
  // that a reading answered.
  const wholeAsked = useRef(0);
  const wholeRead = useRef(-1);
  const load = useCallback(async (): Promise<Flashes> => {
    const all = ids.current;
    const before = shown.current;
    const asking = wholeAsked.current;
    const underway = all.filter((id) => isUnderway(before.get(id)));
    const whole = wholeRead.current !== asking || underway.length === 0;
    const asked = whole ? all : underway;
    const told = asked.length === 0 ? [] : await readFlashes(asked);
    if (whole) {
      wholeRead.current = asking;
    }
    return withTold(before, told, asked, all);
  }, []);
  const watched = useWatched(
    load,
    view,
    (flashes) => ids.current.some((id) => isUnderway(flashes.get(id))),
    {
      interval: () => LIST_INTERVAL_MS,
      unanswered: isUnanswered,
      resting: resting || view === "titles",
    },
  );
  const flashes =
    view === "flashes" && watched.loaded.state === "ready" ? watched.loaded.value : NONE;
  shown.current = flashes;
  const { readNow } = watched;

  // Other rows are read whole: rows drawn as the list is scrolled, a list of other items.
  const idsKey = itemIds.join(" ");
  const drawnKey = useRef(idsKey);
  useEffect(() => {
    if (drawnKey.current !== idsKey) {
      drawnKey.current = idsKey;
      wholeAsked.current += 1;
      readNow();
    }
  }, [idsKey]);

  useEffect(() => {
    const readWhole = () => {
      wholeAsked.current += 1;
      readNow();
    };
    changed.add(readWhole);
    return () => {
      changed.delete(readWhole);
    };
  }, [readNow]);

  // A row with no flash shows the one the column beside the reader writes being written, at once,
  // and is read as the list's flashes on their way are.
  const { replace } = watched;
  useEffect(() => {
    const showBegun = (itemId: string) =>
      replace((before) => {
        const flash = before.get(itemId);
        return flash === undefined || flash.kind === "written" || isUnderway(flash)
          ? before
          : new Map(before).set(itemId, { kind: "writing" });
      });
    begun.add(showBegun);
    return () => {
      begun.delete(showBegun);
    };
  }, [replace]);

  // The column beside the reader hears of each flash the list sees written that it saw not
  // written before.
  const seen = useRef<Flashes>(NONE);
  useEffect(() => {
    const before = seen.current;
    seen.current = flashes;
    for (const [id, flash] of flashes) {
      const was = before.get(id);
      if (flash.kind === "written" && was !== undefined && was.kind !== "written") {
        written.forEach((listener) => listener(id));
      }
    }
  }, [flashes]);

  const { answer } = watched;
  const ask = useCallback(
    async (asked: readonly string[]) => {
      const told = await askFlashes(asked);
      answer((before) => withTold(before, told, asked, ids.current));
    },
    [answer],
  );
  return { flashes, ask };
}
