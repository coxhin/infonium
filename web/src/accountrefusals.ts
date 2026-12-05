import {
  CODE_PLACEHOLDER,
  INVITE_NOTE_CHARACTERS,
  LEAST_NAME_CHARACTERS,
  LEAST_PASSWORD_CHARACTERS,
  MOST_NAME_CHARACTERS,
  MOST_PASSWORD_CHARACTERS,
  WRITTEN_CODE_CHARACTERS,
} from "./accountlimits";
import { Refused, requestReason, type RefusalKind } from "./client";
import { SIGN_IN_ENDED } from "./commonwords";
import type { Say, Words } from "./words";

// That the sign-in has ended and the reader may sign in again: as a request is refused for it,
// and as the entrance says it, the page having loaded again for it.
export const SIGN_IN_AGAIN: Words = {
  zh: `${SIGN_IN_ENDED.zh}，请重新登录。`,
  en: `${SIGN_IN_ENDED.en}. Sign in again.`,
};

// Why an operation on accounts was refused, in the page's own words, by the kind of refusal the
// service gives. An attempt held back says in how many minutes it may be made again, or, where
// that is less than a minute, as where attempts under way hold it back, to try again in a moment.
const REFUSALS: Record<Exclude<RefusalKind, "too_many_attempts">, Words> = {
  accounts_off: {
    zh: "账号没有开启：这里只为一个人服务，不用登录。",
    en: "Accounts are off: infonium serves one person here, who does not sign in.",
  },
  not_signed_in: SIGN_IN_AGAIN,
  wrong_details: { zh: "名字或密码不对。", en: "Wrong name or password." },
  invite_unknown: { zh: "没有这个邀请码。", en: "There is no such invite code." },
  invite_used: { zh: "这个邀请码已经用过了。", en: "This invite code has been used." },
  invite_expired: { zh: "这个邀请码已经过期。", en: "This invite code has expired." },
  invite_revoked: { zh: "这个邀请码已经撤销了。", en: "This invite code has been revoked." },
  invite_not_open: {
    zh: "这个邀请码已经不能用了，不用再撤销。",
    en: "This invite code can no longer be used, so there is nothing to revoke.",
  },
  name_taken: { zh: "这个名字已经有人用了。", en: "This name is taken." },
  name_not_allowed: {
    zh: `名字要有 ${LEAST_NAME_CHARACTERS} 到 ${MOST_NAME_CHARACTERS} 个字符，只能用各种文字、数字和 _ - . 这三个符号。`,
    en: `A name has ${LEAST_NAME_CHARACTERS} to ${MOST_NAME_CHARACTERS} characters: letters of any script, digits, and _ - . only.`,
  },
  password_too_short: {
    zh: `密码至少要有 ${LEAST_PASSWORD_CHARACTERS} 个字符。`,
    en: `A password has at least ${LEAST_PASSWORD_CHARACTERS} characters.`,
  },
  password_too_long: {
    zh: `密码最多 ${MOST_PASSWORD_CHARACTERS} 个字符。`,
    en: `A password has at most ${MOST_PASSWORD_CHARACTERS} characters.`,
  },
  wrong_password: { zh: "当前密码不对。", en: "The current password is wrong." },
  not_admin: { zh: "只有管理员能管理邀请码。", en: "Only the admin may manage invite codes." },
};
const HELD_BACK: Words<(minutes: number) => string> = {
  zh: (minutes) => `失败的次数太多，请 ${minutes} 分钟后再试。`,
  en: (minutes) =>
    minutes === 1
      ? "Too many failed attempts. Try again in a minute."
      : `Too many failed attempts. Try again in ${minutes} minutes.`,
};
const HELD_BACK_MOMENT: Words = {
  zh: "尝试的次数太多，请稍后再试。",
  en: "Too many attempts. Try again in a moment.",
};
// How long an attempt is held back at most, where the answer did not say.
const HELD_BACK_SECONDS = 15 * 60;
const MINUTE_SECONDS = 60;

// The status of a request the service refused as malformed, before it got to the operation: one
// that holds a value it cannot take, as one longer than its field allows. The page's fields take
// no more than the service does, so such a refusal comes where the two have fallen out of step.
const MALFORMED = 422;
// What each field of an account's request takes, by the name the request gives it, said for a
// malformed request by the fields the service named.
const FIELDS_TAKE: Record<string, Words> = {
  name: REFUSALS.name_not_allowed,
  password: REFUSALS.password_too_long,
  current: REFUSALS.password_too_long,
  new: REFUSALS.password_too_long,
  invite: {
    zh: `邀请码是 ${WRITTEN_CODE_CHARACTERS} 个字符，写成 ${CODE_PLACEHOLDER} 这样。`,
    en: `An invite code is ${WRITTEN_CODE_CHARACTERS} characters, written as ${CODE_PLACEHOLDER}.`,
  },
  note: {
    zh: `备注最多 ${INVITE_NOTE_CHARACTERS} 个字符。`,
    en: `A note has at most ${INVITE_NOTE_CHARACTERS} characters.`,
  },
};
// A malformed request whose fields the service named none of those above.
const MALFORMED_ELSE: Words = {
  zh: "服务不接受所填的内容。",
  en: "The service does not take what was filled in.",
};
const SENTENCES_APART: Words = { zh: "", en: " " };

// What the fields a malformed request was refused for take, each said once.
function malformedText(fields: readonly string[], say: Say): string {
  const said = new Set(fields.map((field) => FIELDS_TAKE[field] ?? MALFORMED_ELSE));
  if (said.size === 0) {
    said.add(MALFORMED_ELSE);
  }
  return Array.from(said, (words) => say(words)).join(say(SENTENCES_APART));
}

// Why an operation on accounts failed, said in the language on show: a refusal of the service's
// by its kind, a malformed request by what its fields take, and any other failure, as a service
// that did not answer, as requests say it.
export function accountFailureText(error: unknown, say: Say): string {
  if (!(error instanceof Refused)) {
    return requestReason(error);
  }
  if (error.kind === undefined) {
    return error.status === MALFORMED
      ? malformedText(error.malformed, say)
      : requestReason(error);
  }
  if (error.kind === "too_many_attempts") {
    const seconds = error.retryAfter ?? HELD_BACK_SECONDS;
    return seconds < MINUTE_SECONDS
      ? say(HELD_BACK_MOMENT)
      : say(HELD_BACK)(Math.ceil(seconds / MINUTE_SECONDS));
  }
  return say(REFUSALS[error.kind]);
}
