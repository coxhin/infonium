import { FORMAT_LANGUAGES, type Words } from "./words";

// Words the interface says alike in many places, written once, so that each stays one in both
// languages wherever it is said.

export const CANCEL: Words = { zh: "取消", en: "Cancel" };
export const RETRY: Words = { zh: "重试", en: "Retry" };
export const OPENING: Words = { zh: "正在打开…", en: "Opening…" };

// The service does not answer: as the reason of a request that failed, and while what failed is
// tried again by itself.
export const SERVICE_UNREACHED: Words = { zh: "连不上服务", en: "Cannot reach the service" };
export const SERVICE_RETRYING: Words = {
  zh: "连接不上服务，正在重试…",
  en: "Cannot reach the service. Trying again…",
};

// Between the parts of a line, or of what a screen reader hears of one: a name and its count.
export const PARTS_APART: Words = { zh: "，", en: ", " };

// Names listed in an English sentence: “a”, “b” and “c”.
export const ENGLISH_LIST = new Intl.ListFormat(FORMAT_LANGUAGES.en, { type: "conjunction" });
