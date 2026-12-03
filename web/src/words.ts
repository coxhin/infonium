import { useSyncExternalStore } from "react";
import { deviceKey } from "./devicekeys";
import type { components } from "./protocol";

// The words of the interface in the language the owner chose for it, Chinese or English. Every
// word is written in both, as one value for each language; a component says the value of the
// language on show, and is drawn again, with every other, when the language changes. The language
// comes from the owner's preferences (preferences.ts), and the browser keeps it as well, so that a
// page opens in it before the preferences arrive.
export type InterfaceLanguage = components["schemas"]["InterfaceLanguage"];

// A word, a sentence or any other value that differs between the two languages, given in both:
// one left out does not compile.
export type Words<Value = string> = { readonly [Language in InterfaceLanguage]: Value };

// What a component says, in the language on show, of words given in both.
export type Say = <Value>(words: Words<Value>) => Value;

// The tag Intl formats dates, times and numbers with in each language: English as Britain
// writes it, as the project spells.
export const FORMAT_LANGUAGES: Words = { zh: "zh-CN", en: "en-GB" };

// Names listed in an English sentence: “a”, “b” and “c”.
export const ENGLISH_LIST = new Intl.ListFormat(FORMAT_LANGUAGES.en, { type: "conjunction" });

// Where the browser keeps the language, which is the device's: it stays when an account signs
// out, for the entrance.
const LANGUAGE_KEY = deviceKey("infonium.interfaceLanguage");
const DEFAULT_LANGUAGE: InterfaceLanguage = "zh";
// The language the page says it is in, for the browser's choice of glyphs, hyphenation and
// voice.
const PAGE_LANGUAGES: Words = { zh: "zh-CN", en: "en" };
const SAYINGS: Words<Say> = { zh: (words) => words.zh, en: (words) => words.en };
// Each language of the interface by its own name, whichever is on show.
const INTERFACE_NAMES: Words = { zh: "中文", en: "English" };

const listeners = new Set<() => void>();

function isInterfaceLanguage(value: string | null): value is InterfaceLanguage {
  return value !== null && Object.hasOwn(PAGE_LANGUAGES, value);
}

function keptLanguage(): InterfaceLanguage {
  const kept = localStorage.getItem(LANGUAGE_KEY);
  return isInterfaceLanguage(kept) ? kept : DEFAULT_LANGUAGE;
}

let onShow = keptLanguage();
document.documentElement.lang = PAGE_LANGUAGES[onShow];

function show(language: InterfaceLanguage): void {
  if (language === onShow) {
    return;
  }
  onShow = language;
  document.documentElement.lang = PAGE_LANGUAGES[language];
  listeners.forEach((notify) => notify());
}

// Another window of the app that changes the language changes it here too.
addEventListener("storage", (event) => {
  if (event.key === LANGUAGE_KEY) {
    show(keptLanguage());
  }
});

function onLanguageChange(notify: () => void): () => void {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

// Shows the interface in the language, and keeps it for the next page this browser opens.
export function setInterfaceLanguage(language: InterfaceLanguage): void {
  localStorage.setItem(LANGUAGE_KEY, language);
  show(language);
}

export function useInterfaceLanguage(): InterfaceLanguage {
  return useSyncExternalStore(onLanguageChange, () => onShow);
}

// How a component says words given in both languages: `say({ zh: "设置", en: "Settings" })`. The
// function is the same for as long as the language is.
export function useWords(): Say {
  return SAYINGS[useInterfaceLanguage()];
}

// The words given in the language on show now, for what is said outside a component, as a
// confirmation asked of the browser; a component uses useWords, which draws it again on a change.
export function wordsNow<Value>(words: Words<Value>): Value {
  return words[onShow];
}

// The languages of the interface, each by its own name, as a choice of them offers them.
export function interfaceParts(): { value: InterfaceLanguage; name: string; lang: string }[] {
  return (Object.keys(INTERFACE_NAMES) as InterfaceLanguage[]).map((language) => ({
    value: language,
    name: INTERFACE_NAMES[language],
    lang: language,
  }));
}
