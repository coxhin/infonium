import { settingsLink } from "./links";
import { causeGroup } from "./settingscauses";
import { useWords, type Words } from "./words";
import "./tosettings.css";

const TO_SETTINGS: Words = { zh: "去设置", en: "Go to settings" };

// 「去设置」 after a failure whose reason names a cause the settings page can change, as a model
// that cannot be reached or is not offered: a link to the group of the page that changes it, a
// step of its own, from which Back or 「← 回到…」 comes back here, set apart from the reason by a
// space where it follows it in a line. After any other failure, none.
export function ToSettings({ reason }: { reason: string }) {
  const say = useWords();
  const group = causeGroup(reason);
  return group === undefined ? null : (
    <>
      {" "}
      <a className="to-settings" href={settingsLink(group)}>
        {say(TO_SETTINGS)}
      </a>
    </>
  );
}
