import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ImportInto } from "./adding";
import type { Browsing } from "./browsing";
import { Brand } from "./brand";
import { requestReason, type ItemEntry, type Subscription } from "./client";
import { Interruption } from "./interruption";
import { ItemList } from "./itemlist";
import { isOverruled, keyboardIsNowhere, useOnLanding } from "./keyboarding";
import type { Loaded } from "./loading";
import type { SidebarLayout } from "./sidebarlayout";
import {
  MEDIA_NAMES,
  keyOf,
  listed,
  selectionName,
  type MediaChoice,
  type Selection,
} from "./sidebarselection";
import { Sign } from "./signs";
import { withSubscription } from "./subscriptionlist";
import { SubscribeForm, SubscribingHint } from "./subscriptions";
import { SubscriptionPane } from "./subscriptionpane";
import "./listcolumn.css";

// What the list says where a selection lists nothing, of every media or of one. A media named in
// Latin letters stands a space apart from the Chinese around it, as the interface writes PDF
// elsewhere, and from no punctuation.
function emptyText(selection: Selection, media: MediaChoice): string {
  const name = media === "any" ? "文章" : MEDIA_NAMES[media];
  const of = /^[A-Za-z]/.test(name) ? ` ${name} ` : name;
  switch (selection.kind) {
    case "all":
      return media === "any"
        ? "粘贴一个网址或上传一个文件，它会出现在这里。"
        : `文库里没有${of.trimEnd()}。`;
    case "new":
      return `没有新来源：订阅带来、还没打开看过的${of}会列在这里。`;
    case "unfiled":
      return `不在任何分类里、手动添加的${of}会列在这里。`;
    case "folder":
      return `这个分类里还没有${of.trimEnd()}。可以把订阅或文章拖到侧栏的这个分类上，或用它们的菜单“移到分类…”。`;
    case "subscription":
      return "";
  }
}

// The lists besides the items that the list of a selection rests on: the subscriptions, which
// tell the items that follow one, for 未分类, a folder and a subscription; and the folders, for a
// folder. 全部 and 新来源 need the items alone, which say themselves why they cannot be listed.
// Until the selection the page opens with is decided, the list waits on all three.
type ListName = "items" | "subscriptions" | "folders";
const RESTS_ON: Record<Selection["kind"], ListName[]> = {
  all: [],
  new: [],
  unfiled: ["subscriptions"],
  folder: ["subscriptions", "folders"],
  subscription: ["subscriptions"],
};
const OPENING_RESTS_ON: ListName[] = ["items", "subscriptions", "folders"];
const LIST_NAMES: Record<ListName, string> = {
  items: "文章列表",
  subscriptions: "订阅",
  folders: "分类",
};
type Read = { loaded: Loaded<unknown>; readNow: () => void };

function failure(read: Read): string {
  return read.loaded.state === "failed" ? read.loaded.reason : "";
}

// The list column: under a head that names the selection and the media and counts the items
// listed, the items the sidebar selected, with adding by an address or a file where the selection
// takes it; or the subscription selected, as its panel shows it, whatever the media; or the form
// that subscribes. A list that rests on a list that cannot be read says so, and why, in place of
// a wrong list. In one column, where no sidebar stands beside it, it has a bar at its head with
// the app's mark and name and the press that opens the sidebar over the page.
export function ListColumn({
  entries,
  interrupted,
  refusal,
  selected,
  seen,
  browsing,
  layout,
  onImported,
  onChanged,
}: {
  entries: Loaded<ItemEntry[]>;
  interrupted: boolean;
  // Why reading the list of items again failed, where the service said so.
  refusal: string | undefined;
  selected: string | undefined;
  // The items told as seen from this page.
  seen: ReadonlySet<string>;
  browsing: Browsing;
  layout: SidebarLayout;
  onImported: (entry: ItemEntry) => void;
  // What the library holds has changed by a press in the column.
  onChanged: () => void;
}) {
  const { selection, media, present, subscriptions, folders, placer } = browsing;
  const [unplaced, setUnplaced] = useState<string>();
  const folderMap = useMemo(
    () =>
      new Map(
        (folders.loaded.state === "ready" ? folders.loaded.value : []).map((folder) => [
          folder.id,
          folder,
        ]),
      ),
    [folders.loaded],
  );
  const subscriptionList: Subscription[] =
    subscriptions.loaded.state === "ready" ? subscriptions.loaded.value : [];
  const subscriptionTitles = useMemo(
    () => new Map(subscriptionList.map((subscription) => [subscription.id, subscription.title])),
    [subscriptionList],
  );
  const subscriptionFolders = useMemo(
    () =>
      new Map(
        subscriptionList.flatMap((subscription) => {
          const folder =
            subscription.folder === null ? undefined : folderMap.get(subscription.folder);
          return folder === undefined ? [] : [[subscription.id, folder.name] as const];
        }),
      ),
    [subscriptionList, folderMap],
  );
  const listedEntries = useMemo(
    () =>
      entries.state === "ready" ? listed(entries.value, selection, media, present, seen) : [],
    [entries, selection, media, present, seen],
  );

  const subscribing = browsing.subscribing;
  const name = subscribing ? "订阅" : selectionName(selection, folderMap);
  const listKey = `${keyOf(selection)}|${media}`;
  const view = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  // In one column the sidebar is drawn only when opened: a row of it the keyboard is sent to, as
  // that of a subscription just made, lands the keyboard on the press that opens it.
  useOnLanding(browsing.landing, (asked) => {
    if (
      !isOverruled(asked) &&
      layout.width === "narrow" &&
      !layout.overlaid &&
      keyboardIsNowhere()
    ) {
      opener.current?.focus();
    }
  });
  // Another selection or media is listed from its top, not where the one before was scrolled.
  useLayoutEffect(() => {
    view.current?.scrollTo({ top: 0 });
  }, [listKey]);
  const importInto: ImportInto =
    selection.kind === "folder"
      ? { folderId: selection.folderId, name: folderMap.get(selection.folderId)?.name ?? "" }
      : undefined;
  const lists: Record<ListName, Read> = {
    items: { loaded: entries, readNow: onChanged },
    subscriptions,
    folders,
  };
  const restsOn = browsing.opened ? RESTS_ON[selection.kind] : OPENING_RESTS_ON;
  const unread = restsOn.filter((list) => lists[list].loaded.state === "failed");
  // A list is being opened until the selection the page opens with is decided, and while the
  // lists it rests on are read.
  const waiting =
    unread.length === 0 &&
    (!browsing.opened || restsOn.some((list) => lists[list].loaded.state === "loading"));
  // What the column lists is a selection's items, but while the form that subscribes is open, or
  // a subscription's panel, which names and counts what it holds itself.
  const listsItems = !subscribing && selection.kind !== "subscription";
  const isRead = !waiting && unread.length === 0 && entries.state === "ready";

  function onSubscribed(subscription: Subscription) {
    setUnplaced(undefined);
    browsing.subscribed(subscription).then(
      () => onChanged(),
      (error: unknown) =>
        setUnplaced(`已订阅，但没有放进分类“${importInto?.name ?? ""}”：${requestReason(error)}`),
    );
  }

  return (
    <nav className="library" aria-label="列表">
      {layout.width === "narrow" && (
        <div className="list-brand">
          <button
            ref={opener}
            className="sidebar-opener icon"
            aria-label="打开侧栏"
            aria-expanded={layout.overlaid}
            title="打开侧栏"
            onClick={(event) => layout.open(event.currentTarget)}
          >
            <Sign of="list" />
          </button>
          <h1>
            <Brand />
          </h1>
        </div>
      )}
      <div className="list-head">
        <h2 ref={heading} tabIndex={-1} dir="auto" title={name}>
          {name}
        </h2>
        {listsItems && media !== "any" && (
          <span className="list-media">{MEDIA_NAMES[media]}</span>
        )}
        {listsItems && isRead && listedEntries.length > 0 && (
          <span className="list-count">{listedEntries.length} 篇</span>
        )}
        {subscribing && (
          <button className="quiet" onClick={browsing.stopSubscribing}>
            取消
          </button>
        )}
      </div>
      {subscribing ? (
        <div className="list-view">
          <SubscribeForm onSubscribed={onSubscribed} />
          {unplaced !== undefined && (
            <p className="status failed" role="alert">
              {unplaced}
            </p>
          )}
          {subscriptions.interrupted && <Interruption refusal={subscriptions.refusal} />}
          {subscriptions.loaded.state === "ready" && subscriptionList.length === 0 && (
            <SubscribingHint />
          )}
        </div>
      ) : unread.length > 0 ? (
        <div className="list-view">
          <p className="status failed">
            这里的文章还列不出来，因为{unread.map((list) => LIST_NAMES[list]).join("和")}
            没有读到：{unread.map((list) => failure(lists[list])).join("；")}
            <button onClick={() => unread.forEach((list) => lists[list].readNow())}>重试</button>
          </p>
        </div>
      ) : !waiting && selection.kind === "subscription" && browsing.pane !== undefined ? (
        <SubscriptionPane
          key={browsing.pane.subscriptionId}
          subscriptionId={browsing.pane.subscriptionId}
          sought={browsing.pane.sought}
          again={browsing.pane.again}
          selected={selected}
          seen={seen}
          onView={(subscription) =>
            subscriptions.replace((before) => withSubscription(before, subscription))
          }
          onGone={browsing.left}
          onChanged={onChanged}
        />
      ) : (
        <div className="list-view" ref={view}>
          {waiting ? (
            <p className="status">正在打开…</p>
          ) : (
            <ItemList
              entries={entries}
              listed={listedEntries}
              listKey={listKey}
              importable={selection.kind !== "new"}
              importInto={importInto}
              emptyText={emptyText(selection, media)}
              interrupted={interrupted}
              refusal={refusal}
              selected={selected}
              seen={seen}
              present={subscriptions.loaded.state === "ready" ? present : undefined}
              subscriptionTitles={subscriptionTitles}
              subscriptionFolders={subscriptionFolders}
              placer={placer}
              onImported={onImported}
              onEmptied={() => heading.current?.focus()}
              onRetry={onChanged}
              onOpenFolder={(folderId) => browsing.select({ kind: "folder", folderId })}
            />
          )}
        </div>
      )}
    </nav>
  );
}
