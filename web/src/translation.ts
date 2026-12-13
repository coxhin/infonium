import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ensureTranslation,
  Refused,
  readTranslation,
  retranslateBlock,
  translateAnew,
  type TranslatedBlock,
  type Translation,
} from "./client";
import { reasonOf, useWatched, type Loaded } from "./loading";
import { preferencesSent, usePreferences } from "./preferences";
import { translationChanged, useTranslationWindows } from "./translationwindows";
import { wordsNow, type Words } from "./words";

// How one block's second translation is going.
export type Again = { state: "underway" } | { state: "failed"; reason: string };

// What a round of watching begins with: reading the translation as it stands; reading it and
// asking for it where it was never asked for, as a press on the switch does; asking the service
// to go on with it; asking it to start again from the first block; or checking for a change
// made elsewhere, which only ever reads.
type Asking = "read" | "ask" | "ensure" | "anew" | "refresh";
// A translation started again begins an epoch: what was asked of the one before is dropped.
type Round = { asking: Asking; count: number; epoch: number };
type OfEpoch<Value> = { epoch: number; values: ReadonlyMap<number, Value> };
// The request that began a round, or asked for the translation in it, and whether it has been
// answered.
type Begun = { key: string; request: Promise<Translation>; answered: boolean };

export type TranslationState = {
  // Nothing is loaded for an item until its translation is first wanted.
  loaded: Loaded<Translation> | undefined;
  // The model a translation that starts or goes on is asked of, and the one a block is
  // translated again by; none: the owner's preference, which the service applies.
  model: string | undefined;
  againModel: string | undefined;
  // The tag of the language the translation on show is in, for the elements that draw it.
  lang: string | undefined;
  interrupted: boolean;
  // The blocks translated so far by number. A block keeps its object for as long as its
  // translation stays the same, so that a view drawn from it need not be drawn again.
  blocks: ReadonlyMap<number, TranslatedBlock>;
  again: ReadonlyMap<number, Again>;
  goOn: () => void;
  // Asks for the translation where it was never asked for: a press in the item on a setting that
  // shows it.
  ask: () => void;
  readAgain: () => void;
  anew: () => void;
  translateAgain: (blockNumber: number) => void;
};

type Kept = { translation: Translation; blocks: ReadonlyMap<number, TranslatedBlock> };

const NO_BLOCKS: ReadonlyMap<number, TranslatedBlock> = new Map();

// Why translating one block again was refused, by the status of the refusal, in words a reader
// understands, followed by the service's own words, said as the refusal arrives. The control
// stands only on a translated block, so a block that is not found is one whose item has gone or
// been read anew.
const NOT_ASKED = 409;
const NOT_FOUND = 404;
const MODEL_FAILED = 502;
const AGAIN_REFUSALS = new Map<number, Words>([
  [
    NOT_ASKED,
    {
      zh: "这篇的译文还没有请求过，或被判断为不用翻译，所以没有可以重译的段落。",
      en: "This item's translation has not been asked for, or was judged not needed, so there is no paragraph to translate again.",
    },
  ],
  [
    NOT_FOUND,
    {
      zh: "服务那里找不到这一段了：这一篇可能已被移除，或已重新读取。",
      en: "The service no longer has this paragraph: the item may have been removed or read again.",
    },
  ],
  [
    MODEL_FAILED,
    {
      zh: "模型这次没有给出可用的译文，可以稍后再试。",
      en: "The model gave no usable translation this time. Try again later.",
    },
  ],
]);
const SERVICE_SAID: Words<(said: string, message: string) => string> = {
  zh: (said, message) => `${said}服务说：${message}`,
  en: (said, message) => `${said} The service said: ${message}`,
};

function againFailed(error: unknown): string {
  if (error instanceof Refused) {
    const said = AGAIN_REFUSALS.get(error.status);
    if (said !== undefined) {
      return wordsNow(SERVICE_SAID)(wordsNow(said), error.message);
    }
  }
  return reasonOf(error);
}

function isUnderway(translation: Translation | null): boolean {
  return translation?.progress.kind === "translating";
}

function announced(translation: Translation): Translation {
  translationChanged(translation.document, translation.language.name);
  return translation;
}

function sameBlock(first: TranslatedBlock, second: TranslatedBlock): boolean {
  return (
    first.model === second.model &&
    JSON.stringify(first.segments) === JSON.stringify(second.segments)
  );
}

// Keeps the object of every block whose translation has not changed, so that a translation
// that arrives in pieces changes only the blocks of the latest piece.
function steadied(
  before: ReadonlyMap<number, TranslatedBlock>,
  arrived: TranslatedBlock[],
): ReadonlyMap<number, TranslatedBlock> {
  const blocks = new Map<number, TranslatedBlock>();
  let unchanged = before.size === arrived.length;
  for (const block of arrived) {
    const kept = before.get(block.block_number);
    if (kept !== undefined && sameBlock(kept, block)) {
      blocks.set(block.block_number, kept);
    } else {
      blocks.set(block.block_number, block);
      unchanged = false;
    }
  }
  // An unchanged reading on return need not lay out a long PDF again.
  return unchanged ? before : blocks;
}

function withValue<Value>(
  before: OfEpoch<Value>,
  epoch: number,
  number: number,
  value: Value | undefined,
): OfEpoch<Value> {
  if (before.epoch !== epoch) {
    return before;
  }
  const values = new Map(before.values);
  if (value === undefined) {
    values.delete(number);
  } else {
    values.set(number, value);
  }
  return { epoch, values };
}

// The translation of an item's document into the owner's reading language. It is read the first
// time it is wanted, and asked for only when the service has never been asked for it: by a press
// in the item, or, where the owner has opening translate, as soon as it is wanted; then it is
// watched while it is under way, whatever is wanted afterwards. A translation that stopped goes on
// only when the reader asks it to. A translation that starts or goes on is asked of the model
// given at that moment, and a block translated again of the other model given. Another reading
// language, once the preferences are read, begins anew, as a translation started again does: the
// translation of that language is read, by the same rules, with none of the other's blocks.
export function useTranslation(
  itemId: string,
  documentId: string,
  wanted: boolean,
  model: string | undefined,
  againModel: string | undefined,
): TranslationState {
  const preferences = usePreferences();
  const language = preferences?.reading_language;
  const onOpening = preferences?.translate_on_opening === true;
  const [asked, setAsked] = useState(wanted);
  if (wanted && !asked) {
    setAsked(true);
  }
  const wantedNow = useRef(wanted);
  useEffect(() => {
    wantedNow.current = wanted;
  }, [wanted]);
  const onOpeningNow = useRef(onOpening);
  useEffect(() => {
    onOpeningNow.current = onOpening;
  }, [onOpening]);
  const modelNow = useRef(model);
  useEffect(() => {
    modelNow.current = model;
  }, [model]);
  const [round, setRound] = useState<Round>({ asking: "read", count: 0, epoch: 0 });
  const [translatedAgain, setTranslatedAgain] = useState<OfEpoch<TranslatedBlock>>({
    epoch: 0,
    values: new Map(),
  });
  const [again, setAgain] = useState<OfEpoch<Again>>({ epoch: 0, values: new Map() });
  // The translation on show stays while a new round begins, until the round's first answer
  // takes its place; that of a translation started again, or of another language, holds none of
  // the earlier blocks.
  const [kept, setKept] = useState<Kept>();
  const [readIn, setReadIn] = useState(language);
  if (language !== readIn) {
    setReadIn(language);
    if (readIn !== undefined) {
      const next = round.epoch + 1;
      setRound({ asking: "read", count: round.count + 1, epoch: next });
      setTranslatedAgain({ epoch: next, values: new Map() });
      setAgain({ epoch: next, values: new Map() });
      setKept(undefined);
    }
  }
  const key = asked ? `${itemId}:${round.count}` : `${itemId}:unasked`;

  // A round begun by a press that asks, goes on or starts again begins with that request, so
  // that a press asks once; every other load reads, and a translation the service says was never
  // asked for is asked for only where it is wanted and opening translates. A read waits for the
  // request that began its round, or asked in it: a read that reached the service before it would
  // answer with the run before, which a watch may take for the end. That happens when the watch
  // that sent the request is begun again, as React does once in development, and a watch begun
  // again asks for nothing more: it waits for that answer. Every request waits for the changes of
  // the preferences sent before it, the reading language's among them.
  const begun = useRef<Begun>(undefined);
  function begin(request: Promise<Translation>): Promise<Translation> {
    const started: Begun = { key, request, answered: false };
    const answered = () => {
      started.answered = true;
    };
    request.then(answered, answered);
    begun.current = started;
    return request;
  }
  // What a press asks of the service. A press on the switch reads the translation and asks for
  // it only where it was never asked for: one that stopped goes on only when the reader says so.
  function ensure(): Promise<Translation> {
    return ensureTranslation(itemId, modelNow.current).then(announced);
  }
  function pressed(asking: Exclude<Asking, "read" | "refresh">): Promise<Translation> {
    switch (asking) {
      case "ask":
        return readTranslation(itemId).then((translation) =>
          translation.progress.kind === "unasked" ? ensure() : translation,
        );
      case "ensure":
        return ensure();
      case "anew":
        return translateAnew(itemId, modelNow.current).then(announced);
    }
  }
  // A read begun before a notification or a return to the window may miss a
  // change. A single later read covers it, including the next ordinary poll.
  const behind = useRef(false);
  const shownLanguage = kept?.translation.language.name ?? language;
  function load(): Promise<Translation | null> {
    behind.current = false;
    if (!asked) {
      return Promise.resolve(null);
    }
    const asking = round.asking;
    if (asking === "refresh") {
      // A window coming back only reads. Another device may have read the item
      // anew or changed languages while this reader still shows the previous one.
      // Ignore that answer without restoring blocks since discarded by a restart.
      return preferencesSent()
        .then(() => readTranslation(itemId))
        .then((translation) =>
          translation.document === documentId && translation.language.name === shownLanguage
            ? translation
            : null,
        );
    }
    if (begun.current?.key !== key && asking !== "read") {
      return begin(preferencesSent().then(() => pressed(asking)));
    }
    const before = begun.current?.key === key ? begun.current.request : Promise.resolve();
    return Promise.all([before.catch(() => undefined), preferencesSent()])
      .then(() => readTranslation(itemId))
      .then((translation) => {
        if (
          translation.progress.kind !== "unasked" ||
          !(wantedNow.current && onOpeningNow.current)
        ) {
          return translation;
        }
        const awaited = begun.current;
        return awaited?.key === key && !awaited.answered
          ? awaited.request
          : begin(ensure());
      });
  }
  const watched = useWatched(load, key, isUnderway);
  function refresh() {
    setRound((before) =>
      before === round ? { ...before, asking: "refresh", count: before.count + 1 } : before,
    );
  }
  useTranslationWindows(documentId, shownLanguage, wanted, () => {
    // A press takes precedence and a translation under way is already watched.
    const loaded = watched.loaded;
    if (
      loaded.state === "loading" ||
      watched.interrupted ||
      (loaded.state === "ready" && isUnderway(loaded.value))
    ) {
      behind.current = true;
    } else if (kept !== undefined) {
      refresh();
    }
  });

  useEffect(() => {
    const loaded = watched.loaded;
    if (
      behind.current &&
      wanted &&
      document.visibilityState === "visible" &&
      (loaded.state === "failed" ||
        (loaded.state === "ready" && !isUnderway(loaded.value)))
    ) {
      refresh();
    }
    if (loaded.state === "ready" && loaded.value !== null) {
      const translation = loaded.value;
      // The read after a block was translated again includes it. Keeping its local
      // copy any longer would hide a later translation from another window.
      setTranslatedAgain((before) =>
        before.values.size === 0 ? before : { epoch: before.epoch, values: new Map() },
      );
      setKept((before) => ({
        translation,
        blocks: steadied(before?.blocks ?? NO_BLOCKS, translation.blocks),
      }));
    }
  }, [watched.loaded]);

  // Where opening translates, a translation never asked for, or forgotten by the service while
  // none was on show, is asked for once one is on show again, and once the preferences say
  // that opening translates, though they were read after the translation.
  const keptProgress = kept?.translation.progress.kind;
  useEffect(() => {
    if (wanted && onOpening && keptProgress === "unasked") {
      setRound((before) => ({ ...before, asking: "read", count: before.count + 1 }));
    }
  }, [wanted, onOpening, keptProgress]);

  // A block translated again is newer than any reading of the translation that was under way
  // when it came back; one read later holds it too.
  const blocks = useMemo(() => {
    const read = kept?.blocks ?? NO_BLOCKS;
    if (translatedAgain.values.size === 0) {
      return read;
    }
    const merged = new Map(read);
    translatedAgain.values.forEach((block, number) => merged.set(number, block));
    return merged;
  }, [kept, translatedAgain]);

  const epoch = round.epoch;
  const translateAgain = useCallback(
    (blockNumber: number) => {
      setAgain((before) => withValue(before, epoch, blockNumber, { state: "underway" }));
      preferencesSent()
        .then(() => retranslateBlock(itemId, blockNumber, againModel))
        .then(
          (block) => {
            if (shownLanguage !== undefined) {
              translationChanged(documentId, shownLanguage);
            }
            setTranslatedAgain((before) => withValue(before, epoch, blockNumber, block));
            setAgain((before) => withValue<Again>(before, epoch, blockNumber, undefined));
            // A block translated by itself changes what the translation counts, so it is read
            // again; a round of an earlier epoch is left as it is.
            setRound((before) =>
              before.epoch === epoch
                ? { ...before, asking: "read", count: before.count + 1 }
                : before,
            );
          },
          (error: unknown) =>
            setAgain((before) =>
              withValue(before, epoch, blockNumber, {
                state: "failed",
                reason: againFailed(error),
              }),
            ),
        );
    },
    [itemId, documentId, shownLanguage, epoch, againModel],
  );

  let loaded: Loaded<Translation> | undefined;
  if (!asked) {
    loaded = undefined;
  } else if (watched.loaded.state === "failed" && (round.asking !== "refresh" || !kept)) {
    loaded = watched.loaded;
  } else if (kept !== undefined) {
    loaded = { state: "ready", value: kept.translation };
  } else {
    loaded = { state: "loading" };
  }

  return {
    loaded,
    model,
    againModel,
    lang: kept?.translation.language.tag,
    interrupted: watched.interrupted,
    blocks,
    again: again.values,
    goOn: () => setRound({ ...round, asking: "ensure", count: round.count + 1 }),
    ask: () => {
      setAsked(true);
      setRound({ ...round, asking: "ask", count: round.count + 1 });
    },
    readAgain: () => setRound({ ...round, asking: "read", count: round.count + 1 }),
    anew: () => {
      const next = round.epoch + 1;
      setTranslatedAgain({ epoch: next, values: new Map() });
      setAgain({ epoch: next, values: new Map() });
      setRound({ asking: "anew", count: round.count + 1, epoch: next });
    },
    translateAgain,
  };
}
