import {
  useEffect,
  useId,
  useRef,
  useState,
  type FormEvent,
  type InputHTMLAttributes,
  type ReactNode,
} from "react";
import { notesKept, signOut } from "./account";
import { accountFailureText } from "./accountrefusals";
import {
  changePassword,
  listInvites,
  makeInvite,
  requestReason,
  revokeInvite,
  type Account,
  type ListedInvite,
  type NewInvite,
} from "./client";
import { Group } from "./preferencegroups";
import { Moment, toldAhead, toldPast, useNow } from "./when";
import { useWords, type Say, type Words } from "./words";
import "./accountgroups.css";
import "./heard.css";

// The account's own groups on the settings page, with accounts on: the account, where its password
// is changed and it signs out; and for the admin, the invite codes.

const ACCOUNT = {
  heading: { zh: "账号", en: "Account" },
  line: {
    zh: (name: string, admin: boolean) => `已登录：${name}${admin ? "（管理员）" : ""}。`,
    en: (name: string, admin: boolean) => `Signed in as ${name}${admin ? ", the admin" : ""}.`,
  },
};
const PASSWORD = { zh: "密码", en: "Password" };
const CURRENT_PASSWORD = { zh: "当前密码", en: "Current password" };
const NEW_PASSWORD = { zh: "新密码", en: "New password" };
const NEW_AGAIN = { zh: "再输一次新密码", en: "New password again" };
const CHANGE = { zh: "改密码", en: "Change password" };
const CHANGING = { zh: "正在改…", en: "Changing…" };
const CHANGED = {
  zh: "密码改好了。这个账号在别的设备上的登录都已结束。",
  en: "The password is changed. The account's sign-ins on other devices have ended.",
};
const NOT_CHANGED = { zh: "没有改成：", en: "Not changed: " };
const EMPTY = { zh: "每一项都要填。", en: "Fill in every field." };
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

const INVITES = {
  heading: { zh: "邀请", en: "Invites" },
  line: {
    zh: "一个邀请码让一个人注册一个账号。邀请码 7 天内有效，用一次就作废。",
    en: "An invite code lets one person register an account. It is valid for 7 days and serves once.",
  },
};
// How many days a code made here is valid for.
const INVITE_DAYS = 7;
// The longest note a code keeps, as the service holds it.
const NOTE_CHARACTERS = 200;
const NOTE = { zh: "备注（可不填）", en: "Note (optional)" };
const NOTE_HINT = { zh: "例如给谁的", en: "Who it is for, say" };
const MAKE = { zh: "生成邀请码", en: "Make a code" };
const MAKING = { zh: "正在生成…", en: "Making…" };
const NOT_MADE = { zh: "没有生成：", en: "No code made: " };
const NEW_CODE = { zh: "新的邀请码", en: "New invite code" };
const SHOWN_ONCE = {
  zh: "这个码只在这里显示这一次，离开前请复制下来。",
  en: "This code is shown only now. Copy it before you leave this page.",
};
const COPY = { zh: "复制", en: "Copy" };
const COPIED = { zh: "已复制", en: "Copied" };
const COPIED_SAID = { zh: "邀请码已复制。", en: "The invite code is copied." };
const NOT_COPIED = {
  zh: "没能复制，请选中这个码自己复制。",
  en: "It could not be copied. Select the code and copy it yourself.",
};
const CODES = { zh: "邀请码", en: "Invite codes" };
const READING_CODES = { zh: "正在读取邀请码…", en: "Reading the invite codes…" };
const CODES_UNREAD = { zh: "读不到邀请码：", en: "The invite codes could not be read: " };
const NO_CODES = { zh: "还没有生成过邀请码。", en: "No invite code has been made yet." };
const NO_NOTE = { zh: "（没有备注）", en: "(no note)" };
const MADE: Words<(when: ReactNode) => ReactNode> = {
  zh: (when) => <>{when} 生成</>,
  en: (when) => <>Made {when}</>,
};
const OPEN_UNTIL: Words<(when: string) => string> = {
  zh: (when) => `未使用，${when} 到期`,
  en: (when) => `Open, expires ${when}`,
};
const USED_BY: Words<(name: string, when: string) => string> = {
  zh: (name, when) => `${name} 已用（${when}）`,
  en: (name, when) => `Used by ${name}, ${when}`,
};
const EXPIRED = { zh: "已过期", en: "Expired" };
const REVOKED: Words<(when: string) => string> = {
  zh: (when) => `已撤销（${when}）`,
  en: (when) => `Revoked, ${when}`,
};
const REVOKE = { zh: "撤销", en: "Revoke" };
const REVOKE_ASKED = { zh: "撤销后这个码就不能用了。", en: "Once revoked, the code cannot be used." };
const KEEP = { zh: "不撤销", en: "Keep it" };
const NOT_REVOKED = { zh: "没有撤销：", en: "Not revoked: " };
// How long the copy button says the code was copied.
const COPIED_MS = 2_000;

function unended(sentence: string): string {
  return sentence.replace(/[。.]$/u, "");
}

// A field with its label over it.
function Field({
  label,
  ...field
}: { label: string } & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <div className="account-field">
      <label htmlFor={id}>{label}</label>
      <input id={id} {...field} />
    </div>
  );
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
      <h4 id={headingId} className="account-subheading">
        {say(PASSWORD)}
      </h4>
      <input type="text" autoComplete="username" value={name} readOnly hidden />
      <Field
        label={say(CURRENT_PASSWORD)}
        type="password"
        autoComplete="current-password"
        value={current}
        readOnly={busy}
        onChange={(event) => setCurrent(event.target.value)}
      />
      <Field
        label={say(NEW_PASSWORD)}
        type="password"
        autoComplete="new-password"
        value={next}
        readOnly={busy}
        onChange={(event) => setNext(event.target.value)}
      />
      <Field
        label={say(NEW_AGAIN)}
        type="password"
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
          {say(change.state === "empty" ? EMPTY : DIFFER)}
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
  | { state: "unkept"; reason: string }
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
        setLeaving({ state: "unkept", reason: requestReason(error) });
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
          {say(NOTES_UNKEPT)(leaving.reason)}{" "}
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

// Copies the words of the element by selecting them, for a browser that offers no clipboard to
// the page, as one at an address that is not secure.
function copiedBySelection(element: HTMLElement): boolean {
  const selection = getSelection();
  if (selection === null) {
    return false;
  }
  const range = document.createRange();
  range.selectNodeContents(element);
  selection.removeAllRanges();
  selection.addRange(range);
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    selection.removeAllRanges();
  }
}

async function copied(code: string, element: HTMLElement): Promise<boolean> {
  if (navigator.clipboard !== undefined && isSecureContext) {
    try {
      await navigator.clipboard.writeText(code);
      return true;
    } catch {
      // Refused, as a clipboard the page may not write to now: the selection may still be copied.
    }
  }
  return copiedBySelection(element);
}

// The code just made, shown this once, with a press that copies it and says so.
function NewCode({ code, say }: { code: string; say: Say }) {
  const [copying, setCopying] = useState<"idle" | "copied" | "failed">("idle");
  const shown = useRef<HTMLElement>(null);
  const timer = useRef<number | undefined>(undefined);
  const headingId = useId();

  useEffect(() => () => clearTimeout(timer.current), []);

  async function copy() {
    const element = shown.current;
    if (element === null) {
      return;
    }
    const done = await copied(code, element);
    setCopying(done ? "copied" : "failed");
    clearTimeout(timer.current);
    if (done) {
      timer.current = window.setTimeout(() => setCopying("idle"), COPIED_MS);
    }
  }

  return (
    <div className="new-code" role="group" aria-labelledby={headingId}>
      <p id={headingId} className="new-code-heading">
        {say(NEW_CODE)}
      </p>
      <div className="new-code-row">
        <code ref={shown} className="new-code-text">
          {code}
        </code>
        <button className="primary" onClick={() => void copy()}>
          {say(copying === "copied" ? COPIED : COPY)}
        </button>
      </div>
      <p className="new-code-line">{say(SHOWN_ONCE)}</p>
      <p className="heard" role="status">
        {copying === "copied" ? say(COPIED_SAID) : ""}
      </p>
      {copying === "failed" && (
        <p className="status failed" role="alert">
          {say(NOT_COPIED)}
        </p>
      )}
    </div>
  );
}

function stateText(invite: ListedInvite, now: Date, say: Say) {
  const { state } = invite;
  switch (state.kind) {
    case "open":
      return say(OPEN_UNTIL)(toldAhead(invite.expires, now, say));
    case "used":
      return say(USED_BY)(state.name, toldPast(state.at, now, say));
    case "expired":
      return say(EXPIRED);
    case "revoked":
      return say(REVOKED)(toldPast(state.at, now, say));
  }
}

// One code of the list: its note, when it was made and how it stands, and for an open one, a
// press that revokes it, asked for twice.
function InviteRow({
  invite,
  now,
  say,
  onRevoked,
}: {
  invite: ListedInvite;
  now: Date;
  say: Say;
  onRevoked: () => void;
}) {
  const [revoking, setRevoking] = useState<"idle" | "asking" | "revoking">("idle");
  const [refusal, setRefusal] = useState<unknown>(undefined);

  async function revoke() {
    setRevoking("revoking");
    setRefusal(undefined);
    try {
      await revokeInvite(invite.id);
    } catch (error) {
      setRefusal(error);
    }
    setRevoking("idle");
    onRevoked();
  }

  return (
    <li className="invite" data-state={invite.state.kind}>
      <span className="invite-note">{invite.note === "" ? say(NO_NOTE) : invite.note}</span>
      <span className="invite-state">{stateText(invite, now, say)}</span>
      <span className="invite-made">
        {say(MADE)(<Moment at={invite.made} told={toldPast(invite.made, now, say)} />)}
      </span>
      {invite.state.kind === "open" && revoking === "idle" && (
        <button className="bare" onClick={() => setRevoking("asking")}>
          {say(REVOKE)}
        </button>
      )}
      {revoking !== "idle" && (
        <span className="invite-confirm" role="group" aria-label={say(REVOKE_ASKED)}>
          {say(REVOKE_ASKED)}
          <button
            className="bare danger"
            aria-disabled={revoking === "revoking"}
            onClick={() => revoking === "asking" && void revoke()}
          >
            {say(REVOKE)}
          </button>
          <button className="bare" autoFocus onClick={() => setRevoking("idle")}>
            {say(KEEP)}
          </button>
        </span>
      )}
      {refusal !== undefined && (
        <span className="status failed" role="alert">
          {say(NOT_REVOKED)}
          {accountFailureText(refusal, say)}
        </span>
      )}
    </li>
  );
}

type Listed =
  | { state: "reading" }
  | { state: "read"; invites: ListedInvite[] }
  | { state: "unread"; reason: string };

// The admin's invite codes: a press that makes one, with a note, the code just made, and the list
// of every code made, the newest first.
function InviteGroup({ say }: { say: Say }) {
  const [note, setNote] = useState("");
  const [making, setMaking] = useState(false);
  const [refusal, setRefusal] = useState<unknown>(undefined);
  const [made, setMade] = useState<NewInvite | undefined>(undefined);
  const [listed, setListed] = useState<Listed>({ state: "reading" });
  const now = useNow();
  const listId = useId();

  function readList() {
    listInvites().then(
      (invites) => setListed({ state: "read", invites }),
      (error: unknown) => setListed({ state: "unread", reason: requestReason(error) }),
    );
  }

  useEffect(readList, []);

  async function make(event: FormEvent) {
    event.preventDefault();
    if (making) {
      return;
    }
    setMaking(true);
    setRefusal(undefined);
    try {
      setMade(await makeInvite(note.trim(), INVITE_DAYS));
      setNote("");
    } catch (error) {
      setRefusal(error);
    }
    setMaking(false);
    readList();
  }

  return (
    <Group heading={say(INVITES.heading)} line={say(INVITES.line)} refused={undefined}>
      {() => (
        <>
          <form className="invite-form" onSubmit={(event) => void make(event)}>
            <Field
              label={say(NOTE)}
              placeholder={say(NOTE_HINT)}
              maxLength={NOTE_CHARACTERS}
              value={note}
              readOnly={making}
              onChange={(event) => setNote(event.target.value)}
            />
            <button className="primary" aria-disabled={making}>
              {say(making ? MAKING : MAKE)}
            </button>
          </form>
          {refusal !== undefined && (
            <p className="status failed" role="alert">
              {say(NOT_MADE)}
              {accountFailureText(refusal, say)}
            </p>
          )}
          {made !== undefined && <NewCode key={made.invite.id} code={made.code} say={say} />}
          <h4 id={listId} className="account-subheading">
            {say(CODES)}
          </h4>
          {listed.state === "reading" && <p className="status">{say(READING_CODES)}</p>}
          {listed.state === "unread" && (
            <p className="status failed">
              {say(CODES_UNREAD)}
              {listed.reason}
            </p>
          )}
          {listed.state === "read" &&
            (listed.invites.length === 0 ? (
              <p className="status">{say(NO_CODES)}</p>
            ) : (
              <ul className="invites" aria-labelledby={listId}>
                {listed.invites.map((invite) => (
                  <InviteRow
                    key={invite.id}
                    invite={invite}
                    now={now}
                    say={say}
                    onRevoked={readList}
                  />
                ))}
              </ul>
            ))}
        </>
      )}
    </Group>
  );
}

export function AccountGroups({ account }: { account: Account }) {
  const say = useWords();
  return (
    <>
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
      {account.admin && <InviteGroup say={say} />}
    </>
  );
}
