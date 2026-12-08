import type { Words } from "./words";

// Words the interface says alike in more than one place, written once, so that each stays one
// in both languages wherever it is said.

export const CANCEL: Words = { zh: "取消", en: "Cancel" };
export const RETRY: Words = { zh: "重试", en: "Retry" };
export const TRY_AGAIN: Words = { zh: "再试一次", en: "Try again" };
// The press that declines a question asked before something is removed.
export const KEEP: Words = { zh: "保留", en: "Keep" };
// The press that adds a passage, a statement, an answer or a highlight to a note, as the labels
// of its smaller presses and the hint of an empty list of notes name it too.
export const ADD_TO_NOTE: Words = { zh: "记到笔记", en: "Add to note" };
// The press that offers the folders to move to, and the heading of the menu it opens.
export const MOVE_TO_FOLDER: Words = { zh: "移到分类…", en: "Move to folder…" };
// What is said before why a change of a setting, or of the password, was refused.
export const NOT_CHANGED: Words = { zh: "没有改成：", en: "Not changed: " };
// A password, as the field of the entrance and the heading of its change name it.
export const PASSWORD: Words = { zh: "密码", en: "Password" };
// A form sent with a field left empty.
export const EVERY_FIELD: Words = { zh: "每一项都要填。", en: "Fill in every field." };
// The settings page, as the press that opens it and its title name it.
export const SETTINGS_PAGE: Words = { zh: "设置", en: "Settings" };
// The press that opens the sidebar over the page in one column, at the head of every space.
export const OPEN_SIDEBAR: Words = { zh: "打开侧栏", en: "Open sidebar" };
// The reader's view of the kept page or of the PDF's pages, as the view and its frame name it.
export const ORIGINAL: Words = { zh: "原件", en: "Original" };

export const OPENING: Words = { zh: "正在打开…", en: "Opening…" };
export const OPENING_ORIGINAL: Words = { zh: "正在打开原件…", en: "Opening the original…" };
export const SAVING: Words = { zh: "正在保存…", en: "Saving…" };

// The session of the account signed in has ended: as the reason a request was refused, and where
// the page says so.
export const SIGN_IN_ENDED: Words = { zh: "登录已经结束", en: "The sign-in has ended" };

// The service does not answer: as the reason of a request that failed, and while what failed is
// tried again by itself.
export const SERVICE_UNREACHED: Words = { zh: "连不上服务", en: "Cannot reach the service" };
export const SERVICE_RETRYING: Words = {
  zh: "连接不上服务，正在重试…",
  en: "Cannot reach the service. Trying again…",
};

// Between the parts of a line, or of what a screen reader hears of one: a name and its count.
export const PARTS_APART: Words = { zh: "，", en: ", " };
