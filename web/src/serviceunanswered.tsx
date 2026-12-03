import { readVisitor } from "./account";
import { TRY_AGAIN } from "./commonwords";
import { Entrance } from "./entrance";
import { useWords } from "./words";

// What shows in place of the app where the service did not say whom the app is for: why, and a
// press that asks again.

const UNANSWERED_HEADING = { zh: "打不开 infonium", en: "infonium cannot open" };

export function ServiceUnanswered({ reason }: { reason: string }) {
  const say = useWords();
  return (
    <Entrance>
      <h2 className="entrance-heading">{say(UNANSWERED_HEADING)}</h2>
      <p className="status failed" role="alert">
        {reason}
      </p>
      <button className="primary entrance-send" onClick={readVisitor}>
        {say(TRY_AGAIN)}
      </button>
    </Entrance>
  );
}
