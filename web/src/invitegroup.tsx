import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { INVITE_DAYS, INVITE_NOTE_CHARACTERS } from "./accountlimits";
import { accountFailureText } from "./accountrefusals";
import {
  listInvites,
  makeInvite,
  revokeInvite,
  type ListedInvite,
  type NewInvite,
} from "./client";
import { Field } from "./field";
import { RisenQuestion } from "./menu";
import { Group } from "./settinggroup";
import { Moment, toldAhead, toldPast, useNow } from "./when";
import { useOneColumn } from "./windowwidth";
import { useWords, type Say, type Words } from "./words";
import "./heard.css";
import "./invitegroup.css";

// The admin's invite codes on the settings page, with accounts on: a press that makes one, with a
// note, the code just made, shown this once, and the list of every code made.

const INVITES = {
  heading: { zh: "邀请", en: "Invites" },
  line: {
    zh: `一个邀请码让一个人注册一个账号。邀请码 ${INVITE_DAYS} 天内有效，用一次就作废。`,
    en: `An invite code lets one person register an account. It is valid for ${INVITE_DAYS} days and serves once.`,
  },
};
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
// When a code was made and when it expires, or expired.
const MADE: Words<(made: ReactNode, expires: ReactNode, past: boolean) => ReactNode> = {
  zh: (made, expires) => (
    <>
      {made} 生成，{expires} 到期
    </>
  ),
  en: (made, expires, past) => (
    <>
      Made {made}, {past ? "expired" : "expires"} {expires}
    </>
  ),
};
const OPEN = { zh: "未使用", en: "Open" };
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
      return say(OPEN);
    case "used":
      return say(USED_BY)(state.name, toldPast(state.at, now, say));
    case "expired":
      return say(EXPIRED);
    case "revoked":
      return say(REVOKED)(toldPast(state.at, now, say));
  }
}

// When a code was made and when it expires, or expired.
function Made({ invite, now, say }: { invite: ListedInvite; now: Date; say: Say }) {
  const past = Date.parse(invite.expires) <= now.getTime();
  const expires = past ? toldPast(invite.expires, now, say) : toldAhead(invite.expires, now, say);
  return say(MADE)(
    <Moment at={invite.made} told={toldPast(invite.made, now, say)} />,
    <Moment at={invite.expires} told={expires} />,
    past,
  );
}

// One code of the list: its note, how it stands, when it was made and when it expires, and for an
// open one, a press that revokes it, asked for twice: in the press's place, or in one column in an
// action sheet over it.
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
  const revokeButton = useRef<HTMLButtonElement>(null);
  const oneColumn = useOneColumn();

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
        <Made invite={invite} now={now} say={say} />
      </span>
      {invite.state.kind === "open" && (revoking === "idle" || oneColumn) && (
        <button ref={revokeButton} className="bare" onClick={() => setRevoking("asking")}>
          {say(REVOKE)}
        </button>
      )}
      {revoking !== "idle" && oneColumn && (
        <RisenQuestion
          opener={revokeButton}
          label={say(REVOKE)}
          onLeave={(refocus) => {
            setRevoking("idle");
            if (refocus) {
              revokeButton.current?.focus();
            }
          }}
        >
          <p>{say(REVOKE_ASKED)}</p>
          <div className="choices">
            <button
              className="danger"
              aria-disabled={revoking === "revoking"}
              onClick={() => revoking === "asking" && void revoke()}
            >
              {say(REVOKE)}
            </button>
          </div>
        </RisenQuestion>
      )}
      {revoking !== "idle" && !oneColumn && (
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
  | { state: "unread"; error: unknown };

export function InviteGroup() {
  const say = useWords();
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
      (error: unknown) => setListed({ state: "unread", error }),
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
              maxLength={INVITE_NOTE_CHARACTERS}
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
          <h4 id={listId} className="setting-subheading">
            {say(CODES)}
          </h4>
          {listed.state === "reading" && <p className="status">{say(READING_CODES)}</p>}
          {listed.state === "unread" && (
            <p className="status failed">
              {say(CODES_UNREAD)}
              {accountFailureText(listed.error, say)}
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
