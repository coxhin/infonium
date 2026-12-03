import { useId, type ReactNode } from "react";
import { Brand } from "./brand";
import { Parts } from "./parts";
import { interfaceParts, setInterfaceLanguage, useInterfaceLanguage, useWords } from "./words";
import "./entrance.css";
import "./heard.css";

// The entrance: what stands in place of the app before it opens, as while nobody is signed in or
// where the service does not answer. At its head the app's name and a switch that shows it in
// either language, which this browser keeps; what it holds in a card under them.

const LANGUAGE = { zh: "界面语言", en: "Interface language" };

export function Entrance({ children }: { children: ReactNode }) {
  const say = useWords();
  const language = useInterfaceLanguage();
  const labelId = useId();
  return (
    <div className="entrance">
      <header className="entrance-head">
        <Brand />
        <span id={labelId} className="heard">
          {say(LANGUAGE)}
        </span>
        <Parts
          labelledBy={labelId}
          parts={interfaceParts()}
          chosen={language}
          onChoose={setInterfaceLanguage}
        />
      </header>
      <main className="entrance-main">
        <div className="entrance-card">{children}</div>
      </main>
    </div>
  );
}
