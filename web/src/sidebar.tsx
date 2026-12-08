import {
  useDeferredValue,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { Brand } from "./brand";
import type { Browsing } from "./browsing";
import type { Folder, Subscription } from "./client";
import { RETRY, SETTINGS_PAGE } from "./commonwords";
import { draggedOver } from "./dragging";
import { FolderNameField, type NameDone } from "./foldername";
import { Interruption } from "./interruption";
import { isOverruled, keyboardIsNowhere, useOnLanding, type Landing } from "./keyboarding";
import { SETTINGS_LINK, SPACES, useAddress, type Space } from "./links";
import type { Watched } from "./loading";
import { MediaIcon } from "./mediaicon";
import { OrderMenu } from "./ordermenu";
import { useSidebarDrop } from "./sidebardrop";
import { SHORTCUT_NAME, type SidebarLayout } from "./sidebarlayout";
import {
  MEDIA_CHOICES,
  MEDIA_CHOICE_NAMES,
  NEW_ITEMS,
  keyOf,
  type MediaChoice,
  type Selection,
} from "./sidebarselection";
import { SidebarTree } from "./sidebartree";
import { Sign } from "./signs";
import { SpaceSwitch } from "./spaceswitch";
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
const WITH_SHORTCUT: Words<(name: string) => string> = {
  zh: (name) => `${name}（${SHORTCUT_NAME}）`,
  en: (name) => `${name} (${SHORTCUT_NAME})`,
};
const MEDIA: Words = { zh: "类型", en: "Type" };
const DROP_OUT: Words = { zh: "放在这里，移出分类", en: "Drop here to move it out of its folder" };
const SUBSCRIBE: Words = { zh: "＋ 订阅", en: "+ Subscribe" };
const MAKE_FOLDER: Words = { zh: "＋ 分类", en: "+ Folder" };
// The press of the rail that opens the sidebar, by the media chosen and the count of new items,
// where there are any.
const OPEN: Words<(media: string, fresh: string | undefined) => string> = {
  zh: (media, fresh) => `打开侧栏：${media}${fresh === undefined ? "" : `，${fresh}`}`,
  en: (media, fresh) => `Open sidebar: ${media}${fresh === undefined ? "" : `, ${fresh}`}`,
};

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
// column. Over the page the heading stands elsewhere, in the rail or in the list column's bar,
// and is heard from there: beside the rail, which shows the mark, the head shows the name alone;
// in one column, where it covers the list column's, both.
function SidebarBrand({ overlaid, layout }: { overlaid: boolean; layout: SidebarLayout }) {
  return overlaid ? (
    <div className="sidebar-brand" aria-hidden="true">
      <Brand shown={layout.width === "narrow" ? "both" : "name"} />
    </div>
  ) : (
    <h1 className="sidebar-brand">
      <Brand />
    </h1>
  );
}

// The press that opens the settings page in the reader's place, marked while the page is open: its
// sign alone, or where there is room, its sign and its name.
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
        location.hash = SETTINGS_LINK;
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

// Which space the sidebar is for, where each space leads, the spaces shown so far, whose parts
// of the sidebar stay drawn, and the parts of the other spaces.
export type SidebarSpaces = {
  shown: Space;
  links: Readonly<Record<Space, string>>;
  drawn: ReadonlySet<Space>;
  navs: SpaceNavs;
};

// The whole sidebar: the app's name and the press that folds it in the bar at its head, the switch
// between the spaces, what the space on show selects, and at its foot the settings. The reading
// space's part is the media and the tree, and its foot also holds the presses that subscribe and
// make a folder, and the order. The part of a space drawn before stays drawn while another space is
// on show, out of sight and reach, so that it keeps where it was scrolled. Shown as a column, or
// over the page, where a selection, Escape, a press outside it or the keyboard leaving it closes
// it, and so do a subscription and the settings begun from it; over the page it draws the part of
// the space on show alone. Dragged onto it outside the folders, a subscription or an item leaves
// its folder.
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
  const makeButton = useRef<HTMLButtonElement>(null);
  const mediaName = useId();
  const [naming, setNaming] = useState(false);
  const drop = useSidebarDrop(browsing.placer);

  // Opened over the page, the sidebar takes the keyboard to what its space has selected: the row of
  // the tree that holds it, or the scope marked as the current one.
  useEffect(() => {
    if (overlaid) {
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

  function subscribe() {
    browsing.startSubscribing();
    if (overlaid) {
      layout.close();
    }
  }

  // A folder made by Enter takes the keyboard to its row, and a name given up gives it back to
  // ＋ 分类; where the reader has taken the keyboard elsewhere, it stays there.
  function named(done: NameDone<Folder>) {
    setNaming(false);
    if (done.kind === "answered" && done.keyboard === "kept") {
      browsing.land(keyOf({ kind: "folder", folderId: done.answer.id }));
    } else if (done.kind === "given up") {
      makeButton.current?.focus();
    }
  }

  // ＋ 分类 opens the field, or goes back to the one open, with what was typed in it.
  function startNaming() {
    if (naming) {
      own.current?.querySelector<HTMLElement>(".sidebar-foot .folder-name input")?.focus();
    } else {
      setNaming(true);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (overlaid && event.key === "Escape") {
      event.preventDefault();
      layout.close();
    }
  }

  // Over the list column, the press keeps the sidebar open as a column; in one column, and as a
  // column, it folds it.
  const folding =
    overlaid && layout.width !== "narrow"
      ? { label: say(UNFOLD), press: layout.unfold }
      : { label: say(FOLD), press: overlaid ? layout.close : layout.fold };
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
        <SidebarBrand overlaid={overlaid} layout={layout} />
        <button
          className="sidebar-fold icon"
          aria-label={folding.label}
          title={say(WITH_SHORTCUT)(folding.label)}
          onClick={folding.press}
        >
          <Sign of="sidebar" />
        </button>
      </div>
      <SpaceSwitch shown={spaces.shown} links={spaces.links} />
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
          {space === "read" ? readingPart : spaces.navs[space]}
        </div>
      ))}
      <div className="sidebar-foot">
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
              <button className="quiet" onClick={subscribe}>
                {say(SUBSCRIBE)}
              </button>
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

// The sidebar folded: the app's mark, under it the press that unfolds it, and the media's icons,
// the one chosen marked, with the count of new items; a press on these opens the whole sidebar
// over the list column, and a drag that comes over the rail opens it to be dropped on. At its foot
// stands the press that opens the settings, which closes the sidebar opened over the page. A row of
// the sidebar the keyboard is sent to is not drawn while it is folded: the keyboard lands on the
// press that opens it, whose tree takes it to the row selected.
function Rail({
  media,
  fresh,
  landing,
  layout,
}: {
  media: MediaChoice;
  fresh: number;
  landing: Landing | undefined;
  layout: SidebarLayout;
}) {
  const say = useWords();
  const openedByDrag = useRef(false);
  const opener = useRef<HTMLButtonElement>(null);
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

  const told = say(OPEN)(
    say(MEDIA_CHOICE_NAMES[media]),
    fresh > 0 ? say(NEW_ITEMS)(fresh) : undefined,
  );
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
      <button
        ref={opener}
        className="rail-open icon"
        aria-label={told}
        aria-expanded={layout.overlaid}
        title={told}
        onClick={(event) => (layout.overlaid ? layout.close() : layout.open(event.currentTarget))}
      >
        <Sign of="list" />
        {MEDIA_CHOICES.map((choice) => (
          <span key={choice} className="rail-media" data-chosen={choice === media}>
            <MediaIcon media={choice} />
          </span>
        ))}
        {fresh > 0 && (
          <span className="new-count" aria-hidden="true">
            {fresh}
          </span>
        )}
      </button>
      <SettingsPress className="rail-settings icon" onOpened={layout.close} />
    </div>
  );
}

// The sidebar where the layout puts it: a column; or a rail, and over what is right of it when it
// is opened; or, in one column, nothing until a press opens it over the page.
export function Sidebar({
  browsing,
  layout,
  spaces,
}: {
  browsing: Browsing;
  layout: SidebarLayout;
  spaces: SidebarSpaces;
}) {
  if (layout.pinned) {
    return <SidebarBody overlaid={false} browsing={browsing} layout={layout} spaces={spaces} />;
  }
  return (
    <div className="sidebar-place">
      {layout.width !== "narrow" && (
        <Rail
          media={browsing.media}
          fresh={browsing.tally.fresh}
          landing={browsing.landing}
          layout={layout}
        />
      )}
      {layout.overlaid && (
        <>
          {layout.width === "narrow" && <div className="scrim" aria-hidden="true" />}
          <SidebarBody overlaid browsing={browsing} layout={layout} spaces={spaces} />
        </>
      )}
    </div>
  );
}
