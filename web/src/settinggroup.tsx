import { useId, type ReactNode } from "react";
import { NOT_CHANGED } from "./preferences";
import { useWords } from "./words";
import "./settinggroup.css";

// One group of a page of settings: its heading, a line that says what it does, its choice, and
// why a change of it was refused, if one was. A page that shows groups puts the class
// setting-groups on what holds them.
export function Group({
  heading,
  line,
  refused,
  children,
}: {
  heading: string;
  line: string;
  refused: string | undefined;
  children: (named: { labelledBy: string; describedBy: string }) => ReactNode;
}) {
  const say = useWords();
  const headingId = useId();
  const lineId = useId();
  return (
    <section className="setting" aria-labelledby={headingId}>
      <h3 id={headingId}>{heading}</h3>
      <p id={lineId} className="setting-line">
        {line}
      </p>
      {children({ labelledBy: headingId, describedBy: lineId })}
      {refused !== undefined && (
        <p className="status failed" role="alert">
          {say(NOT_CHANGED)}
          {refused}
        </p>
      )}
    </section>
  );
}
