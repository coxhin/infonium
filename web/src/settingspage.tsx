import { useEffect, useRef } from "react";
import { useVisitor } from "./account";
import { AccountGroup } from "./accountgroup";
import { SETTINGS_PAGE } from "./commonwords";
import { InviteGroup } from "./invitegroup";
import { PreferenceGroups } from "./preferencegroups";
import { ReaderPane } from "./readerpane";
import { setRoomAside } from "./scrolling";
import { useOneColumn } from "./windowwidth";
import { useWords } from "./words";
import "./settingspage.css";

// The settings page, in the reader's place: the owner's preferences, each applied as it is
// chosen, with no press to save them, and with accounts on, the account's own group, and for the
// admin the invite codes. In one column, where the page stands under the list column, it is
// brought into view as it opens; it takes the keyboard to its title, as a press that opened it
// from the sidebar over the page leaves with the sidebar. Why a choice was refused is not said
// again once the page is left.
export function SettingsPage() {
  const say = useWords();
  const oneColumn = useOneColumn();
  const visitor = useVisitor();
  const title = useRef<HTMLHeadingElement>(null);
  const page = useRef<HTMLDivElement>(null);

  // The page is brought into view clear of the reader's head, with the room under the head set
  // aside for this scroll wherever the keyboard is: on the press in the list column that opened
  // the page, or on the title, none is (reading.css), and the page would stand under the head.
  useEffect(() => {
    if (oneColumn) {
      setRoomAside(document.documentElement, true);
      page.current?.scrollIntoView({ block: "start" });
      setRoomAside(document.documentElement, false);
    }
    title.current?.focus({ preventScroll: true });
  }, []);

  return (
    <ReaderPane
      bar={
        <h2 ref={title} className="settings-title" tabIndex={-1}>
          {say(SETTINGS_PAGE)}
        </h2>
      }
    >
      <div ref={page} className="settings-page setting-groups">
        <PreferenceGroups />
        {visitor.kind === "signed_in" && <AccountGroup account={visitor.account} />}
        {visitor.kind === "signed_in" && visitor.account.admin && <InviteGroup />}
      </div>
    </ReaderPane>
  );
}
