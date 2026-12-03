import { useState } from "react";
import { finishWelcome } from "./account";
import { accountFailureText } from "./accountrefusals";
import { Brand } from "./brand";
import { PreferenceGroups } from "./preferencegroups";
import { useWords } from "./words";
import "./welcomepage.css";

// The welcome an account sees once, in place of the app, after it signs in or registers: the
// preferences the account starts with, as the settings page shows them, each kept as it is chosen,
// and a press that opens the app.

const TITLE = { zh: "欢迎", en: "Welcome" };
const LINE = {
  zh: "下面是这个账号的默认设置。每一项选了就保存，以后可以在“设置”里改。",
  en: "These are your account's defaults. Each choice is kept as you make it, and you can change it later in Settings.",
};
const START = { zh: "开始使用", en: "Start" };
const STARTING = { zh: "正在打开…", en: "Opening…" };
const NOT_STARTED = { zh: "打不开：", en: "Could not open: " };

type Starting = { state: "idle" } | { state: "starting" } | { state: "failed"; error: unknown };

export function WelcomePage({ name }: { name: string }) {
  const say = useWords();
  const [starting, setStarting] = useState<Starting>({ state: "idle" });
  const busy = starting.state === "starting";

  async function start() {
    if (busy) {
      return;
    }
    setStarting({ state: "starting" });
    try {
      // Once welcomed, the app takes the page's place.
      await finishWelcome();
    } catch (error) {
      setStarting({ state: "failed", error });
    }
  }

  return (
    <div className="welcome">
      <header className="welcome-head">
        <Brand />
        <span className="welcome-name">{name}</span>
      </header>
      <main className="welcome-page setting-groups">
        <h2 className="welcome-title">{say(TITLE)}</h2>
        <p className="welcome-line">{say(LINE)}</p>
        <PreferenceGroups />
        <div className="welcome-foot">
          <button className="primary" aria-disabled={busy} onClick={() => void start()}>
            {say(busy ? STARTING : START)}
          </button>
          {starting.state === "failed" && (
            <p className="status failed" role="alert">
              {say(NOT_STARTED)}
              {accountFailureText(starting.error, say)}
            </p>
          )}
        </div>
      </main>
    </div>
  );
}
