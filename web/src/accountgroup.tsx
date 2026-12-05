import { useId, useState, type FormEvent } from "react";
import { signOut } from "./account";
import { MOST_PASSWORD_CHARACTERS } from "./accountlimits";
import { accountFailureText } from "./accountrefusals";
import { changePassword, requestReason, type Account } from "./client";
import { EVERY_FIELD, NOT_CHANGED, PASSWORD } from "./commonwords";
import { Field } from "./field";
import { everyTextKept } from "./notekeeping";
import { Group } from "./settinggroup";
import { useWords, type Say, type Words } from "./words";
import "./accountgroup.css";

// The account's group on the settings page, with accounts on: its name, where its password is
// changed, and where it signs out.

const ACCOUNT = {
  heading: { zh: "账号", en: "Account" },
  line: {
    zh: (name: string, admin: boolean) => `已登录：${name}${admin ? "（管理员）" : ""}。`,
    en: (name: string, admin: boolean) => `Signed in as ${name}${admin ? ", the admin" : ""}.`,
  },
};
const CURRENT_PASSWORD = { zh: "当前密码", en: "Current password" };
const NEW_PASSWORD = { zh: "新密码", en: "New password" };
const NEW_AGAIN = { zh: "再输一次新密码", en: "New password again" };
const CHANGE = { zh: "改密码", en: "Change password" };
const CHANGING = { zh: "正在改…", en: "Changing…" };
const CHANGED = {
  zh: "密码改好了。这个账号在别的设备上的登录都已结束。",
  en: "The password is changed. The account's sign-ins on other devices have ended.",
};
const DIFFER = { zh: "两次输入的新密码不一样。", en: "The two new passwords differ." };
const SIGN_OUT = { zh: "退出登录", en: "Sign out" };
const SIGN_OUT_ANYWAY = { zh: "仍然退出", en: "Sign out anyway" };
const KEEPING_NOTES = { zh: "正在保存笔记…", en: "Keeping your notes…" };
const SIGNING_OUT = { zh: "正在退出…", en: "Signing out…" };
// Why a note is not kept may end its sentence itself.
const NOTES_UNKEPT: Words<(reason: string) => string> = {
  zh: (reason) => `有笔记还没保存好：${unended(reason)}。现在退出，没保存的改动就没了。`,
  en: (reason) => `A note is not kept: ${unended(reason)}. Signing out now loses what is not kept.`,
};
const NOT_SIGNED_OUT = { zh: "没能退出：", en: "Could not sign out: " };
// How long signing out waits for the notes of this visit to be kept.
const KEEPING_WAIT_MS = 10_000;
const SECOND_MS = 1000;
const NOT_KEPT_IN_TIME: Words<(seconds: number) => string> = {
  zh: (seconds) => `等了 ${seconds} 秒还没保存完`,
  en: (seconds) => `it is still not kept after ${seconds} seconds`,
};

// The notes of this visit were not kept in the time signing out waits for them.
class NotKeptInTime extends Error {}

function unended(sentence: string): string {
  return sentence.replace(/[。.]$/u, "");
}

// Waits for the notes of this visit to be kept, for a while at most; fails with why one is not.
function notesKept(): Promise<void> {
  return Promise.race([
    everyTextKept(),
    new Promise<void>((_, reject) => {
      setTimeout(() => reject(new NotKeptInTime()), KEEPING_WAIT_MS);
    }),
  ]);
}

// Why a note of this visit is not kept, as signing out says it, in the language on show.
function unkeptReason(error: unknown, say: Say): string {
  return error instanceof NotKeptInTime
    ? say(NOT_KEPT_IN_TIME)(KEEPING_WAIT_MS / SECOND_MS)
    : requestReason(error);
}

type Change =
  | { state: "idle" }
  | { state: "changing" }
  | { state: "changed" }
  | { state: "empty" }
  | { state: "differ" }
  | { state: "refused"; error: unknown };

// Changes the account's password: the current one, and the new one twice. The account's name
// stands in the form, unseen, for the browser to keep the new password under.
function PasswordChange({ name, say }: { name: string; say: Say }) {
  const headingId = useId();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [change, setChange] = useState<Change>({ state: "idle" });
  const busy = change.state === "changing";

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) {
      return;
    }
    if (current === "" || next === "" || again === "") {
      setChange({ state: "empty" });
      return;
    }
    if (next !== again) {
      setChange({ state: "differ" });
      return;
    }
    setChange({ state: "changing" });
    try {
      await changePassword(current, next);
      setCurrent("");
      setNext("");
      setAgain("");
      setChange({ state: "changed" });
    } catch (error) {
      setChange({ state: "refused", error });
    }
  }

  return (
    <form
      className="account-form"
      aria-labelledby={headingId}
      onSubmit={(event) => void submit(event)}
    >
      <h4 id={headingId} className="setting-subheading">
        {say(PASSWORD)}
      </h4>
      <input type="text" autoComplete="username" value={name} readOnly hidden />
      <Field
        label={say(CURRENT_PASSWORD)}
        type="password"
        maxLength={MOST_PASSWORD_CHARACTERS}
        autoComplete="current-password"
        value={current}
        readOnly={busy}
        onChange={(event) => setCurrent(event.target.value)}
      />
      <Field
        label={say(NEW_PASSWORD)}
        type="password"
        maxLength={MOST_PASSWORD_CHARACTERS}
        autoComplete="new-password"
        value={next}
        readOnly={busy}
        onChange={(event) => setNext(event.target.value)}
      />
      <Field
        label={say(NEW_AGAIN)}
        type="password"
        maxLength={MOST_PASSWORD_CHARACTERS}
        autoComplete="new-password"
        value={again}
        readOnly={busy}
        onChange={(event) => setAgain(event.target.value)}
      />
      <div className="account-actions">
        <button aria-disabled={busy}>{say(busy ? CHANGING : CHANGE)}</button>
      </div>
      {change.state === "changed" && (
        <p className="status" role="status">
          {say(CHANGED)}
        </p>
      )}
      {(change.state === "empty" || change.state === "differ") && (
        <p className="status failed" role="alert">
          {say(change.state === "empty" ? EVERY_FIELD : DIFFER)}
        </p>
      )}
      {change.state === "refused" && (
        <p className="status failed" role="alert">
          {say(NOT_CHANGED)}
          {accountFailureText(change.error, say)}
        </p>
      )}
    </form>
  );
}

type Leaving =
  | { state: "idle" }
  | { state: "keeping" }
  | { state: "signing out" }
  | { state: "unkept"; error: unknown }
  | { state: "failed"; error: unknown };

// Signs out once the notes of this visit are kept; where one is not, says why and offers to sign
// out all the same.
function SignOut({ say }: { say: Say }) {
  const [leaving, setLeaving] = useState<Leaving>({ state: "idle" });
  const busy = leaving.state === "keeping" || leaving.state === "signing out";

  async function leave(anyway: boolean) {
    if (busy) {
      return;
    }
    if (!anyway) {
      setLeaving({ state: "keeping" });
      try {
        await notesKept();
      } catch (error) {
        setLeaving({ state: "unkept", error });
        return;
      }
    }
    setLeaving({ state: "signing out" });
    try {
      await signOut();
    } catch (error) {
      setLeaving({ state: "failed", error });
    }
  }

  return (
    <div className="account-actions sign-out">
      <button aria-disabled={busy} onClick={() => void leave(false)}>
        {say(SIGN_OUT)}
      </button>
      {busy && (
        <p className="status" role="status">
          {say(leaving.state === "keeping" ? KEEPING_NOTES : SIGNING_OUT)}
        </p>
      )}
      {leaving.state === "unkept" && (
        <p className="status failed" role="alert">
          {say(NOTES_UNKEPT)(unkeptReason(leaving.error, say))}{" "}
          <button className="bare danger" onClick={() => void leave(true)}>
            {say(SIGN_OUT_ANYWAY)}
          </button>
        </p>
      )}
      {leaving.state === "failed" && (
        <p className="status failed" role="alert">
          {say(NOT_SIGNED_OUT)}
          {accountFailureText(leaving.error, say)}
        </p>
      )}
    </div>
  );
}

export function AccountGroup({ account }: { account: Account }) {
  const say = useWords();
  return (
    <Group
      heading={say(ACCOUNT.heading)}
      line={say(ACCOUNT.line)(account.name, account.admin)}
      refused={undefined}
    >
      {() => (
        <>
          <PasswordChange name={account.name} say={say} />
          <SignOut say={say} />
        </>
      )}
    </Group>
  );
}
