import type { Revision } from "./client";
import { FORMAT_LANGUAGES, wordsNow, type Say, type Words } from "./words";

// How a revision is called wherever the app names one: by its number and the day and time it
// was read, in the reader's own time zone, as the interface's language writes them.
const READ_AT: Intl.DateTimeFormatOptions = { dateStyle: "long", timeStyle: "short" };
const WHEN_READ: Words<Intl.DateTimeFormat> = {
  zh: new Intl.DateTimeFormat(FORMAT_LANGUAGES.zh, READ_AT),
  en: new Intl.DateTimeFormat(FORMAT_LANGUAGES.en, READ_AT),
};
const NAME: Words<(number: number) => string> = {
  zh: (number) => `第 ${number} 次读取`,
  en: (number) => `Revision ${number}`,
};
const TOLD: Words<(name: string, when: string) => string> = {
  zh: (name, when) => `${name}（${when}）`,
  en: (name, when) => `${name} (${when})`,
};

export function whenRead(revision: Revision, say: Say): string {
  return say(WHEN_READ).format(new Date(revision.read));
}

export function revisionName(revision: Revision, say: Say): string {
  return say(NAME)(revision.number);
}

// A revision named with when it was read, as a sentence says it. What is said outside drawing,
// as a reason kept to be shown later, is said in the language on show at the moment.
export function revisionTold(revision: Revision, say: Say = wordsNow): string {
  return say(TOLD)(revisionName(revision, say), whenRead(revision, say));
}
