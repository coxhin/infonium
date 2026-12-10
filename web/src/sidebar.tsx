import {
  useDeferredValue,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";
import { openAddPanel } from "./addpanel";
import { Brand } from "./brand";
import type { Browsing } from "./browsing";
import type { Folder, Subscription } from "./client";
import { RETRY, SETTINGS_PAGE } from "./commonwords";
import { draggedOver } from "./dragging";
import { FolderNameField, type NameDone } from "./foldername";
import { Interruption } from "./interruption";
import { isOverruled, keyboardIsNowhere, useOnLanding, type Landing } from "./keyboarding";
import { SETTINGS_LINK, SPACES, settingsLink, useAddress, type Space } from "./links";
import type { Watched } from "./loading";
import { MediaIcon } from "./mediaicon";
import { InSight } from "./menu";
import { OrderMenu } from "./ordermenu";
import { SearchBox } from "./searchbox";
import { askSearch, asksSearch, SEARCH_KEY } from "./searchkeys";
import { useSidebarDrop } from "./sidebardrop";
import { SHORTCUT_NAME, sidebarOpenerNow, type SidebarLayout } from "./sidebarlayout";
import { MEDIA_CHOICES, MEDIA_CHOICE_NAMES, keyOf, type Selection } from "./sidebarselection";
import { SidebarTree } from "./sidebartree";
import { SETTINGS_GROUP_NAMES, goToGroup, useSettingsGroups } from "./settingspage";
import { Sign } from "./signs";
import {
  SPACE_NAMES,
  SpaceMarks,
  SpaceSwitch,
  spaceHeardAs,
  type SpaceStatus,
} from "./spaceswitch";
import { useWords, type Words } from "./words";
import "./heard.css";
import "./sidebar.css";

const FOLDERS_UNREAD: Words = { zh: "分类没有读到：", en: "The folders could not be read: " };
const SUBSCRIPTIONS_UNREAD: Words = {
  zh: "订阅没有读到：",
  en: "The subscriptions could not be read: ",
};
const SIDEBAR: Words = { zh: "侧栏", en: "Sidebar" };
const UNFOLD: Words = { zh: "展开侧栏", en: "Expand sidebar" };
const FOLD: Words = { zh: "收起侧栏", en: "Collapse sidebar" };
// A press as its title names it, with the keys that press it too.
const WITH_SHORTCUT_KEY: Words<(name: string, key: string) => string> = {
  zh: (name, key) => `${name}（${key}）`,
  en: (name, key) => `${name} (${key})`,
};
const WITH_SHORTCUT: Words<(name: string) => string> = {
  zh: (name) => WITH_SHORTCUT_KEY.zh(name, SHORTCUT_NAME),
  en: (name) => WITH_SHORTCUT_KEY.en(name, SHORTCUT_NAME),
};
const MEDIA: Words = { zh: "类型", en: "Type" };
const DROP_OUT: Words = { zh: "放在这里，移出分类", en: "Drop here to move it out of its folder" };
const MAKE_FOLDER: Words = { zh: "＋ 分类", en: "+ Folder" };
// The press of the rail that opens the sidebar, the sign of the space or the page on show, by its
// name and what it tells.
const OPEN: Words<(shown: string) => string> = {
  zh: (shown) => `打开侧栏：${shown}`,
  en: (shown) => `Open sidebar: ${shown}`,
};
const SPACES_NAME: Words = { zh: "空间", en: "Spaces" };
// The rail's press that brings the search's box over it, and / does too.
const SEARCH: Words = { zh: "搜索", en: "Search" };
// The press that opens the add panel: in the sidebar its sign and its name, on the rail its sign
// alone, heard and shown on hover by the name.
const ADD: Words = { zh: "添加", en: "Add" };
// The link from the settings page back to the space it was opened from, as it is heard; the arrow
// before it is drawn alone.
const BACK_TO: Record<Space, Words> = {
  read: { zh: "回到阅读", en: "Back to reading" },
  notes: { zh: "回到笔记", en: "Back to notes" },
  subscriptions: { zh: "回到订阅", en: "Back to feeds" },
};
const GROUPS: Words = { zh: "设置", en: "Settings" };
// The sign of each space, in the rail.
const SPACE_SIGNS = { read: "read", notes: "notes", subscriptions: "subscription" } as const;

// Whether a press on a link is the plain one that follows it in the page, and not one that opens
// it elsewhere, as in a new tab.
function followedHere(event: MouseEvent): boolean {
  return (
    event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey
  );
}

// The field that names a new folder, as ＋ 分类 opens it: open or not; a folder made by Enter takes
// the keyboard to its row, and a name given up gives it back to ＋ 分类; where the reader has
// taken the keyboard elsewhere, it stays there. ＋ 分类 opens the field, or goes back to the one
// open, with what was typed in it, which stands in the part the field is drawn in.
function useFolderNaming(browsing: Browsing, part: RefObject<HTMLElement | null>) {
  const makeButton = useRef<HTMLButtonElement>(null);
  const [naming, setNaming] = useState(false);

  function named(done: NameDone<Folder>) {
    setNaming(false);
    if (done.kind === "answered" && done.keyboard === "kept") {
      browsing.land(keyOf({ kind: "folder", folderId: done.answer.id }));
    } else if (done.kind === "given up") {
      makeButton.current?.focus();
    }
  }

  function startNaming() {
    if (naming) {
      part.current?.querySelector<HTMLElement>(".folder-name input")?.focus();
    } else {
      setNaming(true);
    }
  }

  return { naming, makeButton, named, startNaming };
}

// What each subscription is called, by its id, for the rows of the search, as far as the list of
// subscriptions is read.
function useSubscriptionTitles(browsing: Browsing): ReadonlyMap<string, string> {
  const loaded = browsing.subscriptions.loaded;
  return useMemo(
    () =>
      new Map(
        loaded.state === "ready"
          ? loaded.value.map((subscription) => [subscription.id, subscription.title])
          : [],
      ),
    [loaded],
  );
}

// The sidebar's own failures: a list it could not read, with why and a way to try again, and a
// service that does not answer.
function ListFailures({
  folders,
  subscriptions,
}: {
  folders: Watched<Folder[]>;
  subscriptions: Watched<Subscription[]>;
}) {
  const say = useWords();
  return (
    <>
      {folders.loaded.state === "failed" && (
        <p className="status failed">
          {say(FOLDERS_UNREAD)}
          {folders.loaded.reason}
          <button onClick={folders.readNow}>{say(RETRY)}</button>
        </p>
      )}
      {subscriptions.loaded.state === "failed" && (
        <p className="status failed">
          {say(SUBSCRIPTIONS_UNREAD)}
          {subscriptions.loaded.reason}
          <button onClick={subscriptions.readNow}>{say(RETRY)}</button>
        </p>
      )}
      {(folders.interrupted || subscriptions.interrupted) && (
        <Interruption refusal={subscriptions.refusal ?? folders.refusal} />
      )}
    </>
  );
}

// The app's mark and name at the head of the sidebar, as the page's heading where the sidebar is a
// column. Over the page the heading stands in the rail, and is heard from there: beside the rail,
// which shows the mark, the head shows the name alone.
function SidebarBrand({ overlaid }: { overlaid: boolean }) {
  return overlaid ? (
    <div className="sidebar-brand" aria-hidden="true">
      <Brand shown="name" />
    </div>
  ) : (
    <h1 className="sidebar-brand">
      <Brand />
    </h1>
  );
}

// The press that opens the settings page, marked while the page is open: its sign alone, or where
// there is room, its sign and its name. On the page, it takes it back to its top, in place of the
// group it was at.
function SettingsPress({
  className,
  named = false,
  onOpened,
}: {
  className: string;
  named?: boolean;
  onOpened: () => void;
}) {
  const say = useWords();
  const open = useAddress().page === "settings";
  return (
    <button
      className={className}
      aria-label={named ? undefined : say(SETTINGS_PAGE)}
      aria-current={open ? "page" : undefined}
      title={named ? undefined : say(SETTINGS_PAGE)}
      onClick={() => {
        if (open) {
          goToGroup(undefined);
        } else {
          location.hash = SETTINGS_LINK;
        }
        onOpened();
      }}
    >
      <Sign of="settings" />
      {named && say(SETTINGS_PAGE)}
    </button>
  );
}

// What the shell puts in the sidebar for each space but the reading space, whose part it draws
// itself: what the space's sidebar selects, between the switch and the foot.
export type SpaceNavs = Readonly<Record<Exclude<Space, "read">, ReactNode>>;

// Which space the sidebar is for, none while the settings page is on show; the space shown last,
// which the settings page leads back to; where each space leads; the spaces shown so far, whose
// parts of the sidebar stay drawn; the parts of the other spaces; and what the spaces tell.
export type SidebarSpaces = {
  shown: Space | undefined;
  last: Space;
  links: Readonly<Record<Space, string>>;
  drawn: ReadonlySet<Space>;
  navs: SpaceNavs;
  status: SpaceStatus;
};

// In the switch's place on the settings page: the link back to the space it was opened from, where
// that space was left, which closes the sidebar laid over the page.
function SettingsBack({ space, link, onLeft }: { space: Space; link: string; onLeft: () => void }) {
  const say = useWords();
  return (
    <a className="settings-back" href={link} onClick={onLeft}>
      <span aria-hidden="true">←</span>
      {say(BACK_TO[space])}
    </a>
  );
}

// The groups of the settings page, each a link to the page at it, which a press goes to in place of
// the group the page is at, as a scope chosen does in a space; the group the address names, or
// with none, the first, is marked. A press on one closes the sidebar laid over the page.
function SettingsGroups({ onChosen }: { onChosen: () => void }) {
  const say = useWords();
  const address = useAddress();
  const groups = useSettingsGroups();
  const headingId = useId();
  const marked = (address.page === "settings" ? address.group : undefined) ?? groups[0];
  return (
    <div className="settings-groups">
      <p id={headingId} className="settings-groups-heading">
        {say(GROUPS)}
      </p>
      <ul aria-labelledby={headingId}>
        {groups.map((group) => (
          <li key={group}>
            <a
              href={settingsLink(group)}
              aria-current={group === marked ? "true" : undefined}
              onClick={(event) => {
                if (followedHere(event)) {
                  event.preventDefault();
                  goToGroup(group);
                  onChosen();
                }
              }}
            >
              {say(SETTINGS_GROUP_NAMES[group])}
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}

// The whole sidebar: the app's name and the press that folds it in the bar at its head; under it,
// in every space, the row of tools, which holds search and 「＋ 添加」; the switch between the spaces, what the
// space on show selects, and at its foot the settings. The reading space's part is the media and
// the tree, and its foot also holds the press that makes a folder, and the order. On the settings
// page the link back to the space it was opened from stands in the switch's place, and the page's
// groups under it. The part of a space drawn before stays drawn while another space or the
// settings page is on show, out of sight and reach, so that it keeps where it was scrolled, and the
// popups opened in it close. Shown as a column, or over the page, where a selection, Escape, a
// press outside it or the keyboard leaving it closes it, and so do the add panel and the settings
// begun from it, a group of the settings chosen and the way back from them; over the page it draws
// the part of what is on show alone. Dragged onto it outside the folders, a subscription or an item
// leaves its folder.
function SidebarBody({
  overlaid,
  browsing,
  layout,
  spaces,
}: {
  overlaid: boolean;
  browsing: Browsing;
  layout: SidebarLayout;
  spaces: SidebarSpaces;
}) {
  const say = useWords();
  const own = useRef<HTMLElement>(null);
  const foot = useRef<HTMLDivElement>(null);
  const mediaName = useId();
  const { naming, makeButton, named, startNaming } = useFolderNaming(browsing, foot);
  const subscriptionTitles = useSubscriptionTitles(browsing);
  const drop = useSidebarDrop(browsing.placer);

  // Opened over the page, the sidebar takes the keyboard to what its space has selected: the row of
  // the tree that holds it, or the scope marked as the current one; but where its search box took
  // the keyboard as it opened, as / asks in one column, it stays there.
  useEffect(() => {
    if (overlaid && !own.current?.contains(document.activeElement)) {
      const selected = ':is(.sidebar-tree [tabindex="0"], [aria-current="true"])';
      own.current
        ?.querySelector<HTMLElement>(`.sidebar-space[data-shown="true"] ${selected}`)
        ?.focus();
    }
  }, [overlaid]);

  useEffect(() => {
    if (!overlaid) {
      return undefined;
    }
    const pressed = (event: PointerEvent) => {
      const target = event.target;
      if (
        target instanceof Element &&
        !own.current?.contains(target) &&
        target.closest(".popup, .rail") === null
      ) {
        layout.close();
      }
    };
    addEventListener("pointerdown", pressed, true);
    return () => removeEventListener("pointerdown", pressed, true);
  }, [overlaid, layout.close]);

  function select(chosen: Selection) {
    browsing.select(chosen);
    if (overlaid) {
      layout.close();
    }
  }

  // The add panel opens over every space, the sidebar laid over the page closed first; the keyboard
  // goes back from the panel to the press that opened the sidebar, the one it opened from being
  // gone with the sidebar.
  function add(event: MouseEvent<HTMLButtonElement>) {
    if (overlaid) {
      layout.close();
      openAddPanel(sidebarOpenerNow());
    } else {
      openAddPanel(event.currentTarget);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (overlaid && event.key === "Escape") {
      event.preventDefault();
      layout.close();
    }
  }

  // Over the list column, the press keeps the sidebar open as a column; as a column, it folds it.
  const folding = overlaid
    ? { label: say(UNFOLD), press: layout.unfold }
    : { label: say(FOLD), press: layout.fold };
  const readingPart = (
    <ReadingPart
      browsing={browsing}
      mediaName={mediaName}
      refusal={drop.refusal}
      dropOn={drop.over ?? undefined}
      onSelect={select}
    />
  );

  return (
    <nav
      ref={own}
      className="sidebar"
      data-overlaid={overlaid}
      data-dropping={drop.over === null}
      aria-label={say(SIDEBAR)}
      onKeyDown={onKeyDown}
      onBlur={(event) => {
        const next = event.relatedTarget;
        if (
          overlaid &&
          next instanceof Element &&
          !own.current?.contains(next) &&
          next.closest(".popup") === null
        ) {
          layout.close();
        }
      }}
      onDragOver={drop.onDragOver}
      onDragLeave={drop.onDragLeave}
      onDrop={drop.onDrop}
    >
      <div className="sidebar-head">
        <SidebarBrand overlaid={overlaid} />
        <button
          className="sidebar-fold icon"
          aria-label={folding.label}
          title={say(WITH_SHORTCUT)(folding.label)}
          onClick={folding.press}
        >
          <Sign of="sidebar" />
        </button>
      </div>
      <div className="sidebar-tools">
        <SearchBox
          subscriptionTitles={subscriptionTitles}
          onOpened={() => overlaid && layout.close()}
        />
        {spaces.shown !== undefined && (
          <button className="primary sidebar-add" onClick={add}>
            <Sign of="add" />
            {say(ADD)}
          </button>
        )}
      </div>
      {spaces.shown === undefined ? (
        <SettingsBack
          space={spaces.last}
          link={spaces.links[spaces.last]}
          onLeft={() => overlaid && layout.close()}
        />
      ) : (
        <SpaceSwitch shown={spaces.shown} links={spaces.links} status={spaces.status} />
      )}
      {SPACES.filter((space) =>
        overlaid ? space === spaces.shown : spaces.drawn.has(space),
      ).map((space) => (
        <div
          key={space}
          className="sidebar-space"
          data-space={space}
          data-shown={space === spaces.shown}
          inert={space !== spaces.shown}
        >
          <InSight value={space === spaces.shown}>
            {space === "read" ? readingPart : spaces.navs[space]}
          </InSight>
        </div>
      ))}
      {spaces.shown === undefined && (
        <div className="sidebar-space" data-space="settings" data-shown="true">
          <SettingsGroups onChosen={() => overlaid && layout.close()} />
        </div>
      )}
      <div ref={foot} className="sidebar-foot">
        {drop.over === null && <p className="drop-out">{say(DROP_OUT)}</p>}
        {spaces.shown !== "read" ? (
          <div className="foot-row">
            <SettingsPress
              className="quiet foot-settings"
              named
              onOpened={() => overlaid && layout.close()}
            />
          </div>
        ) : (
          <>
            {naming && (
              <FolderNameField
                asked={{ kind: "new" }}
                onSend={browsing.placer.make}
                onDone={named}
              />
            )}
            <div className="foot-row">
              <button ref={makeButton} className="quiet" onClick={startNaming}>
                {say(MAKE_FOLDER)}
              </button>
              <SettingsPress className="icon" onOpened={() => overlaid && layout.close()} />
              <OrderMenu order={browsing.order} onChoose={browsing.chooseOrder} />
            </div>
          </>
        )}
      </div>
    </nav>
  );
}

// The reading space's part of the sidebar: the media, and the tree, with what keeps it from being
// drawn or dropped on said above it.
function ReadingPart({
  browsing,
  mediaName,
  refusal,
  dropOn,
  onSelect,
}: {
  browsing: Browsing;
  mediaName: string;
  refusal: Words | undefined;
  dropOn: string | undefined;
  onSelect: (selection: Selection) => void;
}) {
  const say = useWords();
  const { tally, media, order, selection, folders, subscriptions } = browsing;
  // A media chosen narrows the list column at once, and the tree, which may draw again
  // hundreds of rows, after it, in pieces that leave the page free to answer meanwhile.
  const treeMedia = useDeferredValue(media);
  const treeTally = useDeferredValue(tally);
  const folderList = folders.loaded.state === "ready" ? folders.loaded.value : [];
  const subscriptionList = subscriptions.loaded.state === "ready" ? subscriptions.loaded.value : [];
  return (
    <>
      <fieldset className="media-choice seg">
        <legend className="heard">{say(MEDIA)}</legend>
        {MEDIA_CHOICES.map((choice) => (
          <label key={choice} title={say(MEDIA_CHOICE_NAMES[choice])}>
            <input
              type="radio"
              name={mediaName}
              value={choice}
              checked={media === choice}
              onChange={() => browsing.chooseMedia(choice)}
            />
            <MediaIcon media={choice} />
            <span className="heard">{say(MEDIA_CHOICE_NAMES[choice])}</span>
          </label>
        ))}
      </fieldset>
      {refusal !== undefined && (
        <p className="sidebar-said status failed" role="alert">
          {say(refusal)}
        </p>
      )}
      <div className="sidebar-scroll">
        <ListFailures folders={folders} subscriptions={subscriptions} />
        <SidebarTree
          selection={selection}
          tally={treeTally}
          media={treeMedia}
          order={order}
          folders={folderList}
          subscriptions={subscriptionList}
          occupied={browsing.occupied}
          heldIn={browsing.heldIn}
          folded={browsing.folded}
          landing={browsing.landing}
          dropOn={dropOn}
          placer={browsing.placer}
          onSelect={onSelect}
          onFolded={browsing.fold}
          onRename={browsing.rename}
          onDissolve={browsing.dissolve}
        />
      </div>
    </>
  );
}

// The reading tab's first layer on the phone: the media and the tree, as the sidebar has them, and
// under them the presses that make a folder and choose the order. A row chosen opens its list, the
// layer further in.
export function ReadingHome({
  browsing,
  onSelect,
}: {
  browsing: Browsing;
  onSelect: (selection: Selection) => void;
}) {
  const say = useWords();
  const foot = useRef<HTMLDivElement>(null);
  const mediaName = useId();
  const { naming, makeButton, named, startNaming } = useFolderNaming(browsing, foot);
  return (
    <div className="reading-home">
      <ReadingPart
        browsing={browsing}
        mediaName={mediaName}
        refusal={undefined}
        dropOn={undefined}
        onSelect={onSelect}
      />
      <div ref={foot} className="home-foot">
        {naming && (
          <FolderNameField asked={{ kind: "new" }} onSend={browsing.placer.make} onDone={named} />
        )}
        <div className="foot-row">
          <button ref={makeButton} className="quiet" onClick={startNaming}>
            {say(MAKE_FOLDER)}
          </button>
          <OrderMenu order={browsing.order} onChoose={browsing.chooseOrder} />
        </div>
      </div>
    </div>
  );
}

// The sidebar folded: the app's mark, under it the press that unfolds it, and the sign of each
// space, with what the space tells: the reading space its count of new items, the subscriptions
// space a red dot while a check failed. The sign of the space on show is lit, and a press on it
// opens the whole sidebar over what is right of it; a press on another goes to that space, where it
// was left. Under the signs stands the press of the search, which brings the search's box over the
// rail, for one search, as / does. The add press comes next. The settings sign at the foot opens
// settings and closes the sidebar opened over the page. On the settings page a press on it
// opens the sidebar. A drag that comes over the rail opens the sidebar to be dropped on. A row of
// the sidebar the keyboard is sent to is not drawn while it is folded: the keyboard lands on the
// lit press, whose sidebar takes it to the row selected.
function Rail({
  shown,
  links,
  status,
  landing,
  layout,
  searching,
  subscriptionTitles,
}: {
  shown: Space | undefined;
  links: Readonly<Record<Space, string>>;
  status: SpaceStatus;
  landing: Landing | undefined;
  layout: SidebarLayout;
  searching: Searching;
  subscriptionTitles: ReadonlyMap<string, string>;
}) {
  const say = useWords();
  const openedByDrag = useRef(false);
  const opener = useRef<HTMLButtonElement>(null);
  const searchPress = useRef<HTMLButtonElement>(null);
  useOnLanding(landing, (asked) => {
    if (!isOverruled(asked) && !layout.overlaid && keyboardIsNowhere()) {
      opener.current?.focus();
    }
  });

  useEffect(() => {
    const ended = () => {
      if (openedByDrag.current) {
        openedByDrag.current = false;
        layout.close();
      }
    };
    addEventListener("dragend", ended);
    addEventListener("drop", ended);
    return () => {
      removeEventListener("dragend", ended);
      removeEventListener("drop", ended);
    };
  }, [layout.close]);

  // The lit press opens the sidebar over the page, and closes it again.
  function opening(shownAs: string) {
    const told = say(OPEN)(shownAs);
    return {
      ref: opener,
      "aria-current": "page" as const,
      "aria-expanded": layout.overlaid,
      "aria-label": told,
      title: told,
      onClick: (event: MouseEvent<HTMLButtonElement>) =>
        layout.overlaid ? layout.close() : layout.open(event.currentTarget),
    };
  }

  return (
    <div
      className="rail"
      onDragEnter={(event) => {
        if (draggedOver(event) !== undefined && !layout.overlaid && opener.current !== null) {
          openedByDrag.current = true;
          layout.open(opener.current);
        }
      }}
    >
      <h1>
        <Brand shown="mark" />
      </h1>
      <button
        className="rail-unfold icon"
        aria-label={say(UNFOLD)}
        title={say(WITH_SHORTCUT)(say(UNFOLD))}
        onClick={layout.unfold}
      >
        <Sign of="sidebar" />
      </button>
      <ul className="rail-spaces" aria-label={say(SPACES_NAME)}>
        {SPACES.map((space) => {
          const sign = (
            <>
              <Sign of={SPACE_SIGNS[space]} />
              <SpaceMarks space={space} status={status} counted />
            </>
          );
          const heardAs = spaceHeardAs(space, status, true, say);
          return (
            <li key={space}>
              {space === shown ? (
                <button className="rail-space icon" {...opening(heardAs)}>
                  {sign}
                </button>
              ) : (
                <a
                  className="rail-space icon"
                  href={links[space]}
                  aria-label={heardAs}
                  title={say(SPACE_NAMES[space])}
                >
                  {sign}
                </a>
              )}
            </li>
          );
        })}
      </ul>
      <button
        ref={searchPress}
        className="rail-search icon"
        aria-label={say(SEARCH)}
        aria-expanded={searching.open}
        title={say(WITH_SHORTCUT_KEY)(say(SEARCH), SEARCH_KEY)}
        onClick={() => (searching.open ? searching.close() : searching.start())}
      >
        <Sign of="search" />
      </button>
      {searching.open && (
        <SearchFloat
          press={searchPress}
          subscriptionTitles={subscriptionTitles}
          onDone={searching.close}
        />
      )}
      {shown !== undefined && (
        <button
          className="rail-add icon"
          aria-label={say(ADD)}
          title={say(ADD)}
          onClick={(event) => {
            searching.close();
            if (layout.overlaid) {
              layout.close();
            }
            openAddPanel(event.currentTarget);
          }}
        >
          <Sign of="add" />
        </button>
      )}
      {shown === undefined ? (
        <button className="rail-settings icon" {...opening(say(SETTINGS_PAGE))}>
          <Sign of="settings" />
        </button>
      ) : (
        <SettingsPress className="rail-settings icon" onOpened={layout.close} />
      )}
    </div>
  );
}

// Whether the search's box stands over the rail, and the ways to bring it there and take it away.
type Searching = { open: boolean; start: () => void; close: () => void };

// The search's box over the rail, for one search: it takes the keyboard as it comes, and goes as
// the search is left or what it found is opened. A press on the rail's press of the search, which
// takes it away, is not one outside it.
function SearchFloat({
  press,
  subscriptionTitles,
  onDone,
}: {
  press: RefObject<HTMLButtonElement | null>;
  subscriptionTitles: ReadonlyMap<string, string>;
  onDone: () => void;
}) {
  return createPortal(
    <div className="search-float">
      <SearchBox
        subscriptionTitles={subscriptionTitles}
        floating
        opener={press}
        onOpened={onDone}
        onLeft={onDone}
      />
    </div>,
    document.body,
  );
}

// / brings the keyboard to the search from wherever nothing takes typed words: to the box in the
// sidebar where it is drawn, or to the box over the rail.
function useSearchKey(layout: SidebarLayout, searching: Searching): void {
  const latest = useRef({ layout, searching });
  latest.current = { layout, searching };
  useEffect(() => {
    const keyed = (event: globalThis.KeyboardEvent) => {
      if (!asksSearch(event)) {
        return;
      }
      event.preventDefault();
      const now = latest.current;
      if (now.layout.pinned || now.layout.overlaid) {
        askSearch();
      } else {
        now.searching.start();
      }
    };
    addEventListener("keydown", keyed);
    return () => removeEventListener("keydown", keyed);
  }, []);
}

// The sidebar where the layout puts it: a column; or a rail, and over what is right of it when it
// is opened. In one column the phone's tabs stand in its place (app.tsx).
export function Sidebar({
  browsing,
  layout,
  spaces,
}: {
  browsing: Browsing;
  layout: SidebarLayout;
  spaces: SidebarSpaces;
}) {
  const [floating, setFloating] = useState(false);
  const searching: Searching = {
    open: floating,
    start: () => {
      setFloating(true);
      askSearch();
    },
    close: () => setFloating(false),
  };
  useSearchKey(layout, searching);
  // The box over the rail goes when the window takes another layout, and with it the rail.
  useEffect(() => setFloating(false), [layout.width, layout.pinned]);
  const subscriptionTitles = useSubscriptionTitles(browsing);
  if (layout.pinned) {
    return <SidebarBody overlaid={false} browsing={browsing} layout={layout} spaces={spaces} />;
  }
  return (
    <div className="sidebar-place">
      <Rail
        shown={spaces.shown}
        links={spaces.links}
        status={spaces.status}
        landing={browsing.landing}
        layout={layout}
        searching={searching}
        subscriptionTitles={subscriptionTitles}
      />
      {layout.overlaid && (
        <SidebarBody overlaid browsing={browsing} layout={layout} spaces={spaces} />
      )}
    </div>
  );
}
