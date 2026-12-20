import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useVisitor } from "./account";
import { AccountGroup } from "./accountgroup";
import { SETTINGS_PAGE } from "./commonwords";
import { InviteGroup } from "./invitegroup";
import { nothingPressedYet } from "./keyboarding";
import { SETTINGS_LINK, settingsLink, type SettingsGroup } from "./links";
import { LayerBar } from "./phone";
import { PluginGroup } from "./plugingroup";
import { PreferenceGroups } from "./preferencegroups";
import { Sign } from "./signs";
import { replaceAddress } from "./stepping";
import { useWords, type Words } from "./words";
import "./settingspage.css";

// The groups of the settings page by their names, as the sidebar lists them.
export const SETTINGS_GROUP_NAMES: Record<SettingsGroup, Words> = {
  interface: { zh: "界面", en: "Interface" },
  reading: { zh: "阅读与翻译", en: "Reading and translation" },
  models: { zh: "模型", en: "Models" },
  account: { zh: "账号", en: "Account" },
  plugins: { zh: "插件连接", en: "Plugin connections" },
  invites: { zh: "邀请", en: "Invites" },
};

// The groups the page shows to whom it is for: the preferences', and with accounts on the
// account's own, and for the admin the invite codes.
export function useSettingsGroups(): readonly SettingsGroup[] {
  const visitor = useVisitor();
  const signedIn = visitor.kind === "signed_in";
  const admin = signedIn && visitor.account.admin;
  return [
    "interface",
    "reading",
    "models",
    ...(signedIn ? (["account", "plugins"] as const) : []),
    ...(admin ? (["invites"] as const) : []),
  ];
}

// Brings a group of the page into view under the page's bar, or with none, the page's top. The
// page scrolls by itself beside a sidebar, and in one column with the window.
function bringIntoView(group: SettingsGroup | undefined): void {
  const part =
    group === undefined
      ? null
      : document.querySelector<HTMLElement>(`.settings-part[data-group="${group}"]`);
  if (part !== null) {
    part.scrollIntoView({ block: "start" });
  } else {
    document.querySelector(".settings-pane")?.scrollTo({ top: 0 });
    scrollTo({ top: 0 });
  }
}

// Goes to a group of the settings page, or with none to its top, as a press in the sidebar does on
// the page: in place of the address the page is at, without a step of its own, as a scope chosen
// does in a space; where the page is at that address already, the group is brought into view again.
export function goToGroup(group: SettingsGroup | undefined): void {
  const link = group === undefined ? SETTINGS_LINK : settingsLink(group);
  if (location.hash === link) {
    bringIntoView(group);
  } else {
    replaceAddress(link);
  }
}

// The settings tab's first layer on the phone: a link to each group the page shows, which opens
// the group alone, a layer further in.
export function SettingsHome() {
  const say = useWords();
  const groups = useSettingsGroups();
  return (
    <ul className="settings-home">
      {groups.map((group) => (
        <li key={group}>
          <a href={settingsLink(group)}>
            <span className="settings-home-name">{say(SETTINGS_GROUP_NAMES[group])}</span>
            <Sign of="onward" />
          </a>
        </li>
      ))}
    </ul>
  );
}

// What the reader does that ends the hold of a group in view: a move of the page of their own, or
// a press, which may change what the page holds.
const OWN_MOVES = ["wheel", "touchstart", "pointerdown", "keydown"] as const;

// A group of the page: the settings it holds, which an address brings into view together.
function SettingsPart({ group, children }: { group: SettingsGroup; children: ReactNode }) {
  return (
    <div className="settings-part" data-group={group}>
      {children}
    </div>
  );
}

// The settings page, right of the sidebar, in no space: its title in a bar of its own, and under it
// the groups, the owner's preferences, each applied as it is chosen, with no press to save them,
// and with accounts on, the account's own group, and for the admin the invite codes. The group the
// address names is brought into view, and held there while the groups are drawn, as the
// preferences and the models are read, until the reader moves the page or presses anything; with
// none named, the page stands at its top. It takes the keyboard to its title as it opens, as a
// press that opened it from the sidebar over the page leaves with the sidebar; opened as the app
// loads, before anything is pressed, with no ring round it, which the browser would draw then.
// Why a choice was refused is not said again once the page is left. On the phone the page is the
// settings tab's second layer, which shows the group alone, under the bar with ‹ to the tab's
// first layer and the group's name as its title; the window keeps where it was scrolled there as
// at any layer (phone.tsx).
export function SettingsPage({
  group,
  alone,
}: {
  group: SettingsGroup | undefined;
  alone: boolean;
}) {
  const say = useWords();
  const visitor = useVisitor();
  const titleId = useId();
  const title = useRef<HTMLHeadingElement>(null);
  const groups = useRef<HTMLDivElement>(null);
  const [quiet, setQuiet] = useState(nothingPressedYet);
  const shows = (shown: SettingsGroup) => !alone || shown === group;

  useEffect(() => {
    title.current?.focus({ preventScroll: true });
  }, []);

  // The groups rise into place as the page opens, which moves them without resizing them: the
  // group is brought into view again once they stand still. The hold ends as the page is left,
  // before the window is scrolled for what is shown next.
  useLayoutEffect(() => {
    const drawn = groups.current;
    if (drawn === null || alone) {
      return;
    }
    let held = true;
    const place = () => held && drawn.isConnected && bringIntoView(group);
    const holding = new ResizeObserver(place);
    const letGo = () => {
      held = false;
      holding.disconnect();
    };
    bringIntoView(group);
    holding.observe(drawn);
    drawn.addEventListener("animationend", place);
    for (const move of OWN_MOVES) {
      addEventListener(move, letGo, { capture: true, passive: true });
    }
    return () => {
      letGo();
      drawn.removeEventListener("animationend", place);
      for (const move of OWN_MOVES) {
        removeEventListener(move, letGo, { capture: true });
      }
    };
  }, [group, alone]);

  return (
    <div className="settings-pane" role="main" aria-labelledby={titleId}>
      <LayerBar to="home" />
      <div className="settings-bar">
        <h2
          ref={title}
          id={titleId}
          className="settings-title"
          tabIndex={-1}
          data-quiet={quiet || undefined}
          onBlur={() => setQuiet(false)}
        >
          {alone && group !== undefined
            ? say(SETTINGS_GROUP_NAMES[group])
            : say(SETTINGS_PAGE)}
        </h2>
      </div>
      <div ref={groups} className="settings-page setting-groups">
        <PreferenceGroups
          arranged={(parts) => (
            <>
              {shows("interface") && (
                <SettingsPart group="interface">{parts.interfaceLanguage}</SettingsPart>
              )}
              {shows("reading") && (
                <SettingsPart group="reading">
                  {parts.readingLanguage}
                  {parts.onOpening}
                  {parts.autoFlash}
                  {parts.autoPdfWorks}
                </SettingsPart>
              )}
              {shows("models") && <SettingsPart group="models">{parts.models}</SettingsPart>}
            </>
          )}
        />
        {visitor.kind === "signed_in" && shows("account") && (
          <SettingsPart group="account">
            <AccountGroup account={visitor.account} />
          </SettingsPart>
        )}
        {visitor.kind === "signed_in" && shows("plugins") && (
          <SettingsPart group="plugins"><PluginGroup /></SettingsPart>
        )}
        {visitor.kind === "signed_in" && visitor.account.admin && shows("invites") && (
          <SettingsPart group="invites">
            <InviteGroup />
          </SettingsPart>
        )}
      </div>
    </div>
  );
}
