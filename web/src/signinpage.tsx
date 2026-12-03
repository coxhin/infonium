import {
  useId,
  useRef,
  useState,
  type ClipboardEvent,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import { register, signIn } from "./account";
import {
  CODE_PLACEHOLDER,
  LEAST_NAME_CHARACTERS,
  LEAST_PASSWORD_CHARACTERS,
  MOST_NAME_CHARACTERS,
  MOST_PASSWORD_CHARACTERS,
  WRITTEN_CODE_CHARACTERS,
} from "./accountlimits";
import { accountFailureText, SIGN_IN_AGAIN } from "./accountrefusals";
import { EVERY_FIELD, PASSWORD } from "./commonwords";
import { Entrance } from "./entrance";
import { Field } from "./field";
import { useInterfaceLanguage, useWords, type Say } from "./words";
import "./signinpage.css";

// The entrance while nobody is signed in, with accounts on: signing in with a name and a
// password, and registering with an invite code, in the language the entrance is shown in, which
// a registration gives the account. Each refusal is said in the page's words. A field takes no
// more characters than the service does.

const WAYS = { zh: "登录或注册", en: "Sign in or register" };
const SIGN_IN = { zh: "登录", en: "Sign in" };
const SIGNING_IN = { zh: "正在登录…", en: "Signing in…" };
const REGISTER = { zh: "注册", en: "Register" };
const REGISTERING = { zh: "正在注册…", en: "Registering…" };
const NAME = { zh: "名字", en: "Name" };
const AGAIN = { zh: "再输一次密码", en: "Password again" };
const INVITE = { zh: "邀请码", en: "Invite code" };
const INVITE_LINE = {
  zh: "注册要用管理员给你的邀请码，一个码只能注册一个账号。",
  en: "Registering takes an invite code from the admin. A code makes one account.",
};
const NAME_HINT = {
  zh: `${LEAST_NAME_CHARACTERS} 到 ${MOST_NAME_CHARACTERS} 个字符：文字、数字和 _ - .`,
  en: `${LEAST_NAME_CHARACTERS} to ${MOST_NAME_CHARACTERS} characters: letters, digits and _ - .`,
};
const PASSWORD_HINT = {
  zh: `至少 ${LEAST_PASSWORD_CHARACTERS} 个字符`,
  en: `At least ${LEAST_PASSWORD_CHARACTERS} characters`,
};
const DIFFER = { zh: "两次输入的密码不一样。", en: "The two passwords differ." };

type Way = "sign in" | "register";

// A code pasted with spaces or a line's end around it, as it may be copied from a message, goes in
// without them, so that the field's limit, which a code fills, does not cut off its end.
function pasteCode(event: ClipboardEvent<HTMLInputElement>, onPasted: (code: string) => void) {
  const field = event.currentTarget;
  const pasted = event.clipboardData.getData("text/plain");
  const code = pasted.trim();
  if (code === pasted || field.readOnly) {
    return;
  }
  event.preventDefault();
  const start = field.selectionStart ?? field.value.length;
  const end = field.selectionEnd ?? start;
  const typed = field.value.slice(0, start) + code + field.value.slice(end);
  onPasted(typed.slice(0, WRITTEN_CODE_CHARACTERS));
}

type Sending =
  | { state: "idle" }
  | { state: "sending" }
  | { state: "empty" }
  | { state: "differ" }
  | { state: "refused"; error: unknown };

function Said({ sending, say }: { sending: Sending; say: Say }) {
  switch (sending.state) {
    case "empty":
    case "differ":
      return (
        <p className="status failed" role="alert">
          {say(sending.state === "empty" ? EVERY_FIELD : DIFFER)}
        </p>
      );
    case "refused":
      return (
        <p className="status failed" role="alert">
          {accountFailureText(sending.error, say)}
        </p>
      );
    default:
      return null;
  }
}

// The two ways in, as tabs: the arrows move between them, and the one with the keyboard is shown.
function Ways({
  way,
  onChoose,
  ids,
  say,
}: {
  way: Way;
  onChoose: (way: Way) => void;
  ids: Record<Way, { tab: string; panel: string }>;
  say: Say;
}) {
  const ways: { value: Way; name: string }[] = [
    { value: "sign in", name: say(SIGN_IN) },
    { value: "register", name: say(REGISTER) },
  ];
  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
      event.preventDefault();
      const next: Way = way === "sign in" ? "register" : "sign in";
      const chosen = event.key === "Home" ? "sign in" : event.key === "End" ? "register" : next;
      onChoose(chosen);
      document.getElementById(ids[chosen].tab)?.focus();
    }
  }
  return (
    <div className="seg entrance-ways" role="tablist" aria-label={say(WAYS)} onKeyDown={onKeyDown}>
      {ways.map(({ value, name }) => (
        <button
          key={value}
          id={ids[value].tab}
          type="button"
          role="tab"
          aria-selected={value === way}
          aria-controls={value === way ? ids[value].panel : undefined}
          tabIndex={value === way ? 0 : -1}
          onClick={() => onChoose(value)}
        >
          {name}
        </button>
      ))}
    </div>
  );
}

export function SignInPage({ ended }: { ended: boolean }) {
  const say = useWords();
  const language = useInterfaceLanguage();
  const [way, setWay] = useState<Way>("sign in");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [invite, setInvite] = useState("");
  const [again, setAgain] = useState("");
  const [sending, setSending] = useState<Sending>({ state: "idle" });
  const [endedSaid, setEndedSaid] = useState(ended);
  // The keyboard is put in the first field as the page opens; a way chosen later leaves it on the
  // tab, where the arrows move it.
  const [switched, setSwitched] = useState(false);
  const passwordField = useRef<HTMLInputElement>(null);
  const ids: Record<Way, { tab: string; panel: string }> = {
    "sign in": { tab: useId(), panel: useId() },
    register: { tab: useId(), panel: useId() },
  };
  const busy = sending.state === "sending";

  function choose(chosen: Way) {
    if (chosen !== way && !busy) {
      setWay(chosen);
      setSwitched(true);
      setPassword("");
      setAgain("");
      setSending({ state: "idle" });
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy) {
      return;
    }
    setEndedSaid(false);
    const typed = way === "sign in" ? [name, password] : [invite, name, password, again];
    if (typed.some((value) => value === "")) {
      setSending({ state: "empty" });
      return;
    }
    if (way === "register" && password !== again) {
      setSending({ state: "differ" });
      return;
    }
    setSending({ state: "sending" });
    try {
      // Once in, the app takes the page's place.
      await (way === "sign in"
        ? signIn(name, password)
        : register({ invite, name, password, interface_language: language }));
    } catch (error) {
      setSending({ state: "refused", error });
      // A sign-in refused is tried again with the password typed anew; a registration refused
      // keeps what was typed, as most of it is right.
      if (way === "sign in") {
        setPassword("");
        passwordField.current?.focus();
      }
    }
  }

  return (
    <Entrance>
      <Ways way={way} onChoose={choose} ids={ids} say={say} />
      {endedSaid && (
        <p className="status entrance-ended" role="status">
          {say(SIGN_IN_AGAIN)}
        </p>
      )}
      <form
        key={way}
        id={ids[way].panel}
        className="entrance-form"
        role="tabpanel"
        aria-labelledby={ids[way].tab}
        onSubmit={(event) => void submit(event)}
      >
        {way === "register" && (
          <>
            <p className="entrance-line">{say(INVITE_LINE)}</p>
            <Field
              label={say(INVITE)}
              placeholder={CODE_PLACEHOLDER}
              maxLength={WRITTEN_CODE_CHARACTERS}
              autoComplete="off"
              autoCapitalize="characters"
              autoCorrect="off"
              spellCheck={false}
              value={invite}
              readOnly={busy}
              onChange={(event) => setInvite(event.target.value)}
              onPaste={(event) => pasteCode(event, setInvite)}
            />
          </>
        )}
        <Field
          label={say(NAME)}
          hint={way === "register" ? say(NAME_HINT) : undefined}
          maxLength={MOST_NAME_CHARACTERS}
          autoComplete="username"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          autoFocus={!switched}
          value={name}
          readOnly={busy}
          onChange={(event) => setName(event.target.value)}
        />
        <Field
          ref={passwordField}
          label={say(PASSWORD)}
          hint={way === "register" ? say(PASSWORD_HINT) : undefined}
          type="password"
          maxLength={MOST_PASSWORD_CHARACTERS}
          autoComplete={way === "sign in" ? "current-password" : "new-password"}
          value={password}
          readOnly={busy}
          onChange={(event) => setPassword(event.target.value)}
        />
        {way === "register" && (
          <Field
            label={say(AGAIN)}
            type="password"
            maxLength={MOST_PASSWORD_CHARACTERS}
            autoComplete="new-password"
            value={again}
            readOnly={busy}
            onChange={(event) => setAgain(event.target.value)}
          />
        )}
        <button className="primary entrance-send" aria-disabled={busy}>
          {way === "sign in"
            ? say(busy ? SIGNING_IN : SIGN_IN)
            : say(busy ? REGISTERING : REGISTER)}
        </button>
        <Said sending={sending} say={say} />
      </form>
    </Entrance>
  );
}
