import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import {
  nameSpeaker,
  readSpeakers,
  type Block,
  type ItemDocument,
  type Speakers,
} from "./client";
import { WATCH_INTERVAL_MS } from "./loading";
import { usePress } from "./pressing";
import { useWords, type Say, type Words } from "./words";
import "./speakers.css";

// How long a name may be, as the service holds it to.
const NAME_LENGTH = 120;
const NONE: Speakers = { names: {}, numbers: {}, awaited: false };
// What a paragraph of a recording goes by that none of its speakers speaks: an announcer, a
// sponsor, a clip that is played, a question from the hall.
const OTHER_VOICES: Words = { zh: "其他声音", en: "Other voices" };
// What a speaker nobody has named goes by: the number the service gives them, in the words of
// the interface. The service keeps the Chinese as the speaker's name, which the models are told.
const NUMBERED_SPEAKER: Words<(number: number) => string> = {
  zh: (number) => `说话人 ${number}`,
  en: (number) => `Speaker ${number}`,
};
const SAVE: Words = { zh: "保存", en: "Save" };
const SAVING_NAMES: Words = { zh: "保存中…", en: "Saving…" };
const NOT_RENAMED: Words = { zh: "没有改名：", en: "Not renamed: " };
const NAMING: Words = { zh: "说话人 · 修改名字", en: "Speakers · Change names" };
const RECOGNISING: Words = { zh: "（正在辨认名字…）", en: " (recognising names…)" };
const NAMES_USED: Words = {
  zh: "改后用于整份文稿，以及之后写的摘要和回答；重新读取后也保留。",
  en:
    "A name changed here is used in the whole transcript and in the digests and answers " +
    "written after it, and is kept when the item is read again.",
};

// The speakers as the service tells them. The service may be older than the page, and send none,
// or none of their numbers.
function told(speakers: Speakers | undefined): Speakers {
  return { ...NONE, ...speakers };
}

// The speakers of a document on show, as the document came with them, as the reader names them,
// and, while a model is being asked who they are, as the service has them by then. A speaker the
// reader names goes by a number no more.
export function useSpeakers(
  itemDocument: ItemDocument,
): [Speakers, (speaker: string, name: string) => void] {
  const [speakers, setSpeakers] = useState<Speakers>(() => told(itemDocument.speakers));
  useEffect(() => setSpeakers(told(itemDocument.speakers)), [itemDocument]);
  useEffect(() => {
    if (!speakers.awaited) {
      return;
    }
    let current = true;
    const timer = setTimeout(() => {
      readSpeakers(itemDocument.id).then(
        (now) => current && setSpeakers(told(now)),
        // The service may be on its way back: the same speakers, put on show anew, are asked
        // after again.
        () => current && setSpeakers((before) => ({ ...before })),
      );
    }, WATCH_INTERVAL_MS);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [itemDocument.id, speakers]);
  const named = useCallback(
    (speaker: string, name: string) =>
      setSpeakers((before) => ({
        ...before,
        names: { ...before.names, [speaker]: name },
        numbers: Object.fromEntries(
          Object.entries(before.numbers).filter(([numbered]) => numbered !== speaker),
        ),
      })),
    [],
  );
  return [speakers, named];
}

function speakerOf(block: Block | undefined): string | undefined {
  return block?.kind === "paragraph" ? (block.speaker ?? undefined) : undefined;
}

// The name a speaker goes by: the number they go by until they are named, or their name.
function nameOf(speakers: Speakers, speaker: string, say: Say): string | undefined {
  const number = speakers.numbers[speaker];
  return number === undefined ? speakers.names[speaker] : say(NUMBERED_SPEAKER)(number);
}

// Who speaks from a block on, where the block before it is spoken by someone else or by nobody:
// the name of a speaker, or that it is none of them. Nothing where no speakers are told apart.
export function speakerFrom(
  blocks: Block[],
  number: number,
  speakers: Speakers,
  say: Say,
): string | undefined {
  const block = blocks[number];
  const before = blocks[number - 1];
  if (block?.kind !== "paragraph" || Object.keys(speakers.names).length === 0) {
    return undefined;
  }
  const speaker = speakerOf(block);
  if (before?.kind === "paragraph" && speakerOf(before) === speaker) {
    return undefined;
  }
  return speaker === undefined ? say(OTHER_VOICES) : nameOf(speakers, speaker, say);
}

// The name above what a speaker says. It is drawn by the stylesheet, so that a selection copies
// none of it, and read out once, as a note.
export function SpeakerLabel({ name }: { name: string | undefined }) {
  return name === undefined ? null : (
    <span className="speaker-label" role="note" aria-label={name} data-name={name} />
  );
}

// A field for a speaker's name, which starts from the one they go by, as the interface says it.
// The keyboard stays in it while the name is sent, and after. Of the answer only this speaker's
// name is taken: names sent one after another may be answered the other way round.
function SpeakerName({
  documentId,
  speaker,
  name,
  onNamed,
}: {
  documentId: string;
  speaker: string;
  name: string;
  onNamed: (speaker: string, name: string) => void;
}) {
  const say = useWords();
  const [typed, setTyped] = useState(name);
  const { press, ask } = usePress();
  const fieldId = useId();
  const asking = press.state === "asking";
  const wanted = typed.trim();
  const nothingToSend = wanted === "" || wanted === name;

  // A name that comes to be recognised takes the place of the one before in a field left as it
  // was, and of none that the reader is writing in.
  const shown = useRef(name);
  useEffect(() => {
    const before = shown.current;
    shown.current = name;
    setTyped((typed) => (typed === before ? name : typed));
  }, [name]);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!asking && !nothingToSend) {
      ask(
        () => nameSpeaker(documentId, speaker, wanted),
        (speakers) => {
          const kept = speakers.names[speaker] ?? wanted;
          setTyped(kept);
          onNamed(speaker, kept);
        },
      );
    }
  }

  return (
    <form onSubmit={submit}>
      <label htmlFor={fieldId}>{name}</label>
      <input
        id={fieldId}
        maxLength={NAME_LENGTH}
        autoComplete="off"
        spellCheck={false}
        readOnly={asking}
        value={typed}
        onChange={(event) => setTyped(event.target.value)}
      />
      <button aria-disabled={asking || nothingToSend}>{say(asking ? SAVING_NAMES : SAVE)}</button>
      {press.state === "refused" && (
        <p className="status failed" role="alert">
          {say(NOT_RENAMED)}
          {press.reason}
        </p>
      )}
    </form>
  );
}

// Where the reader names the speakers of the document on show.
export function SpeakerNames({
  documentId,
  speakers,
  onNamed,
}: {
  documentId: string;
  speakers: Speakers;
  onNamed: (speaker: string, name: string) => void;
}) {
  const say = useWords();
  const names = Object.entries(speakers.names);
  if (names.length === 0) {
    return null;
  }
  return (
    <details className="speaker-names">
      <summary>
        {say(NAMING)}
        {speakers.awaited && say(RECOGNISING)}
      </summary>
      <p className="hint">{say(NAMES_USED)}</p>
      {names.map(([speaker, name]) => (
        <SpeakerName
          key={`${documentId}:${speaker}`}
          documentId={documentId}
          speaker={speaker}
          name={nameOf(speakers, speaker, say) ?? name}
          onNamed={onNamed}
        />
      ))}
    </details>
  );
}
