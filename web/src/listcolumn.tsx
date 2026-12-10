import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ImportInto } from "./adding";
import type { Browsing } from "./browsing";
import { Brand } from "./brand";
import {
  isUnanswered,
  listTrash,
  requestReason,
  unseenItems,
  type ItemEntry,
  type Subscription,
} from "./client";
import { CANCEL, OPENING, OPEN_SIDEBAR, RETRY } from "./commonwords";
import { isNew } from "./entry";
import { ListViewSwitch } from "./flashview";
import { Interruption } from "./interruption";
import { ItemList } from "./itemlist";
import { isOverruled, keyboardIsNowhere, useOnLanding } from "./keyboarding";
import { addressLink, addressNow, readScopeAddress, useAddress } from "./links";
import { LIST_INTERVAL_MS, useWatched, type Loaded, type Watched } from "./loading";
import { deletesForGood, useMarksHeard } from "./readingmarks";
import { useRememberedListView } from "./remembered";
import type { SidebarLayout } from "./sidebarlayout";
import {
  MEDIA_CHOICE_NAMES,
  keyOf,
  listed,
  selectionName,
  type MediaChoice,
  type Selection,
} from "./sidebarselection";
import { Sign } from "./signs";
import { moveSpace, readingPlace, spaceShown, useKeptPlaces } from "./spaces";
import { withSubscription } from "./subscriptionlist";
import { SubscribeForm, SubscribingHint } from "./subscriptions";
import { SubscriptionPane } from "./subscriptionpane";
import { checkKey } from "./subscriptionstate";
import { EmptyTrash, KEPT_THIRTY_DAYS } from "./trashing";
import { useNow } from "./when";
import { useWords, type Say, type Words } from "./words";
import "./listcolumn.css";

// What a list of each media holds, as the sentences about it name it. In Chinese a media named in
// Latin letters stands a space apart from the Chinese around it, as the interface writes PDF
// elsewhere, and from no punctuation.
const HELD: Words<Record<MediaChoice, string>> = {
  zh: { any: "文章", web: "网页", pdf: " PDF ", recording: "录音" },
  en: { any: "items", web: "web pages", pdf: "PDFs", recording: "recordings" },
};
// What a list says where it lists nothing, by what a list of the media chosen holds.
const EMPTY_TEXTS: Record<
  Exclude<Selection["kind"], "subscription">,
  Words<(held: string, media: MediaChoice) => string>
> = {
  all: {
    zh: (held, media) =>
      media === "any"
        ? "粘贴一个网址或上传一个文件，它会出现在这里。"
        : `文库里没有${held.trimEnd()}。`,
    en: (held, media) =>
      media === "any"
        ? "Paste an address or upload a file, and it appears here."
        : `There are no ${held} in the library.`,
  },
  new: {
    zh: (held) => `没有新来源：订阅带来、还没打开看过的${held}会列在这里。`,
    en: (held) =>
      `No new items: the ${held} your subscriptions bring are listed here until you open them.`,
  },
  unfiled: {
    zh: (held) => `不在任何分类里、手动添加的${held}会列在这里。`,
    en: (held) => `The ${held} you added that are in no folder are listed here.`,
  },
  folder: {
    zh: (held) =>
      `这个分类里还没有${held.trimEnd()}。可以把订阅或文章拖到侧栏的这个分类上，或用它们的菜单“移到分类…”。`,
    en: (held) =>
      `This folder holds no ${held} yet. Drag subscriptions or items onto it in the sidebar, or choose “Move to folder…” in their menu.`,
  },
  later: {
    zh: (held) =>
      `稍后读里没有${held.trimEnd()}。在一篇的“⋯”菜单里或阅读器头上按“稍后读”，它就会列在这里。`,
    en: (held) =>
      `No ${held} to read later. Choose “Read later” in an item’s ⋯ menu or at the head of the reader, and it is listed here.`,
  },
  archive: {
    zh: (held) =>
      `归档里没有${held.trimEnd()}。在一篇的“⋯”菜单里或阅读器头上按“归档”，它就会列在这里，也仍在原来的分类里。`,
    en: (held) =>
      `No ${held} archived. Choose “Archive” in an item’s ⋯ menu or at the head of the reader, and it is listed here, and stays in its folder.`,
  },
  trash: {
    zh: (held, media) => (media === "any" ? "回收站是空的。" : `回收站里没有${held.trimEnd()}。`),
    en: (held, media) => (media === "any" ? "The trash is empty." : `The trash holds no ${held}.`),
  },
};
// The selections whose list takes adding by an address or a file, into the selection.
const IMPORTABLE: ReadonlySet<Selection["kind"]> = new Set(["all", "unfiled", "folder"]);

// What the list says where a selection lists nothing, of every media or of one.
function emptyText(selection: Selection, media: MediaChoice, say: Say): string {
  return selection.kind === "subscription"
    ? ""
    : say(EMPTY_TEXTS[selection.kind])(say(HELD)[media], media);
}

// The lists besides the items that the list of a selection rests on: the subscriptions, which
// tell the items that follow one, for 未分类, a folder and a subscription; and the folders, for a
// folder. 全部, 新来源, 稍后读 and 归档 need the items alone, which say themselves why they cannot
// be listed, and 回收站 its own list, which does as well. Until the selection the page opens with
// is decided, the list waits on all three.
type ListName = "items" | "subscriptions" | "folders";
const RESTS_ON: Record<Selection["kind"], ListName[]> = {
  all: [],
  new: [],
  later: [],
  unfiled: ["subscriptions"],
  folder: ["subscriptions", "folders"],
  subscription: ["subscriptions"],
  archive: [],
  trash: [],
};
const OPENING_RESTS_ON: ListName[] = ["items", "subscriptions", "folders"];
const LIST_NAMES: Record<ListName, Words> = {
  items: { zh: "文章列表", en: "the list of items" },
  subscriptions: { zh: "订阅", en: "the subscriptions" },
  folders: { zh: "分类", en: "the folders" },
};
const LISTS_APART: Words = { zh: "和", en: " and " };
const REASONS_APART: Words = { zh: "；", en: "; " };
// That the items cannot be listed because the lists named could not be read; why follows.
const UNLISTED: Words<(lists: string) => string> = {
  zh: (lists) => `这里的文章还列不出来，因为${lists}没有读到：`,
  en: (lists) => `The items here cannot be listed yet, because ${lists} could not be read: `,
};
const SUBSCRIBE: Words = { zh: "订阅", en: "Subscribe" };
const LIST: Words = { zh: "列表", en: "List" };
const ITEMS: Words<(count: number) => string> = {
  zh: (count) => `${count} 篇`,
  en: (count) => (count === 1 ? "1 item" : `${count} items`),
};
const NO_FRESH: Words = {
  zh: "这个订阅没有新来源：它列出的文章都打开看过了。",
  en: "This subscription has no new items: everything it lists has been opened.",
};
type Read = { loaded: Loaded<unknown>; readNow: () => void };

function failure(read: Read): string {
  return read.loaded.state === "failed" ? read.loaded.reason : "";
}

// Whether the list of the subscription selected holds its new items alone: while the reading
// space's address asks for them (#/read/subscriptions/{id}/new), and after, while an item opened
// from them is open, until the reader lists all of them, the address names a scope, as the
// subscription's own, or the selection leaves the subscription. The address asks for them however
// late the selection follows it, as on the reading space's first drawing. Listing all of them puts
// the subscription's address in place of one that asks for its new items, without a step of its
// own.
function useFreshOnly(selection: Selection): { freshOnly: boolean; listAll: () => void } {
  const place = readingPlace(useAddress(), useKeptPlaces());
  const subscriptionId = selection.kind === "subscription" ? selection.subscriptionId : undefined;
  // The subscription whose new items the address last asked for, kept for when it asks no more.
  const [kept, setKept] = useState<string>();
  const placeKey = addressLink({ page: "read", place });
  useEffect(() => {
    if (place.kind === "fresh") {
      setKept(place.subscriptionId);
    } else if (place.kind === "scope") {
      setKept(undefined);
    }
  }, [placeKey]);
  const selected = useRef(subscriptionId);
  useEffect(() => {
    const before = selected.current;
    selected.current = subscriptionId;
    if (before === kept && before !== subscriptionId) {
      setKept(undefined);
    }
  }, [subscriptionId]);
  const asked =
    place.kind === "fresh" ? place.subscriptionId : place.kind === "scope" ? undefined : kept;

  function listAll() {
    setKept(undefined);
    const now = addressNow();
    if (now.page === "read" && now.place.kind === "fresh" && subscriptionId !== undefined) {
      moveSpace(readScopeAddress({ kind: "subscription", subscriptionId }), "replace");
    }
  }

  return { freshOnly: subscriptionId !== undefined && asked === subscriptionId, listAll };
}

const NO_ITEMS: ReadonlySet<string> = new Set();

// The items a subscription's count of new items counts, read while its new items alone are listed:
// as they are first listed, and again as the list of subscriptions sees that count or a check of
// the subscription change; not while the reading space is out of sight.
function useUnseen(
  subscriptionId: string | undefined,
  listed: Subscription | undefined,
  resting: boolean,
): Watched<ReadonlySet<string>> {
  const load = useCallback(
    async () =>
      subscriptionId === undefined ? NO_ITEMS : new Set(await unseenItems(subscriptionId)),
    [subscriptionId],
  );
  const watched = useWatched(load, subscriptionId ?? "", () => false, {
    unanswered: isUnanswered,
    resting: resting || subscriptionId === undefined,
  });
  const told = listed === undefined ? "" : `${listed.unseen}|${checkKey(listed)}`;
  const toldBefore = useRef({ subscriptionId, told });
  useEffect(() => {
    const before = toldBefore.current;
    toldBefore.current = { subscriptionId, told };
    if (before.subscriptionId === subscriptionId && before.told !== told) {
      watched.readNow();
    }
  }, [subscriptionId, told]);
  return watched;
}

// The list column: under a head that names the selection and the media and counts the items
// listed, the items the sidebar selected, with adding by an address or a file where the selection
// takes it; or the subscription selected, under a head of its own, with what it brought whatever
// the media, or with its new items alone where the address asks for them; or the form that
// subscribes. Every list shows its items by their titles or with their flashes, as the reader last
// chose in this browser at the head of any of them. A list that rests on a list that cannot be
// read says so, and why, in place of a wrong list. In one column, where no sidebar stands beside
// it, it has a bar at its head with the app's mark and name and the press that opens the sidebar
// over the page.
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
  const say = useWords();
  const { selection, media, present, subscriptions, folders, placer } = browsing;
  // Why a subscription made was not put in the folder selected.
  const [unplaced, setUnplaced] = useState<Words>();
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
  // The trash's items are not among the library's, and are read apart, while its list is on show.
  // What this page does to the trash changes them at once.
  const resting = spaceShown(useAddress()) !== "read";
  const inTrash = selection.kind === "trash";
  const trash = useWatched(listTrash, "trash", () => false, {
    interval: () => LIST_INTERVAL_MS,
    unanswered: isUnanswered,
    resting: resting || !inTrash,
  });
  // The item open, deleted for good, leaves the reader for the trash's list (app.tsx).
  const openDeleted = useRef(false);
  useMarksHeard((change) => {
    if (change.kind === "seen") {
      return;
    }
    const held = trash.loaded.state === "ready" ? trash.loaded.value : [];
    openDeleted.current = selected !== undefined && deletesForGood(change, selected);
    switch (change.kind) {
      case "changed": {
        const { entry } = change;
        if (entry.trash !== null || held.some((other) => other.id === entry.id)) {
          trash.answer((before) => [
            ...(entry.trash === null ? [] : [entry]),
            ...before.filter((other) => other.id !== entry.id),
          ]);
        }
        break;
      }
      case "deleted":
        trash.answer((before) => before.filter((other) => other.id !== change.itemId));
        break;
      case "deletedEach": {
        // Those named that the library still holds stay as they are now; the rest are gone.
        const named = new Set(change.named);
        const stayed = new Map(change.stayed.map((entry) => [entry.id, entry]));
        trash.answer((before) =>
          before.flatMap((entry) => {
            const now = named.has(entry.id) ? stayed.get(entry.id) : entry;
            return now !== undefined && now.trash !== null ? [now] : [];
          }),
        );
        break;
      }
    }
  });
  const now = useNow();
  const shownEntries = inTrash ? trash.loaded : entries;
  const listedEntries = useMemo(
    () =>
      shownEntries.state === "ready"
        ? listed(shownEntries.value, selection, media, present, seen)
        : [],
    [shownEntries, selection, media, present, seen],
  );

  const subscribing = browsing.subscribing;
  const [listView, chooseListView] = useRememberedListView();
  const name = subscribing ? say(SUBSCRIBE) : selectionName(selection, folderMap, say);
  const listKey = `${keyOf(selection)}|${media}`;
  const view = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  // In one column the sidebar is drawn only when opened: a row of it the keyboard is sent to, as
  // that of a subscription just made, lands the keyboard on the press that opens it.
  // The keyboard, gone with the item open as it was deleted for good, goes to the list's head.
  useEffect(() => {
    if (selected === undefined && openDeleted.current) {
      openDeleted.current = false;
      if (keyboardIsNowhere()) {
        heading.current?.focus();
      }
    }
  }, [selected]);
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
  // The column lists the selection's items, but where it shows the form that subscribes, whose
  // head tells neither a media nor how many, or a subscription, which has a head of its own.
  const listsItems = !subscribing && selection.kind !== "subscription";
  const isRead = !waiting && unread.length === 0 && shownEntries.state === "ready";
  // The subscription selected, shown with a head of its own in place of the column's.
  const pane =
    !subscribing && unread.length === 0 && !waiting && selection.kind === "subscription"
      ? browsing.pane
      : undefined;
  const { freshOnly, listAll } = useFreshOnly(selection);
  const paneListed = subscriptionList.find(
    (subscription) => subscription.id === pane?.subscriptionId,
  );
  // Its new items alone are those its count of new items counts, whichever subscription brought
  // them, but those seen since; they wait for the items and for which those are.
  const unseen = useUnseen(
    pane !== undefined && freshOnly ? pane.subscriptionId : undefined,
    paneListed,
    resting,
  );
  const unseenIds = unseen.loaded.state === "ready" ? unseen.loaded.value : NO_ITEMS;
  const freshEntries = useMemo(
    () =>
      pane !== undefined && freshOnly && entries.state === "ready"
        ? entries.value.filter((entry) => unseenIds.has(entry.id) && isNew(entry, seen))
        : [],
    [pane?.subscriptionId, freshOnly, entries, unseenIds, seen],
  );
  const freshLoaded: Loaded<ItemEntry[]> =
    unseen.loaded.state === "ready"
      ? entries
      : unseen.loaded.state === "failed"
        ? { state: "failed", reason: unseen.loaded.reason }
        : { state: "loading" };

  function onSubscribed(subscription: Subscription) {
    setUnplaced(undefined);
    const folderName = importInto?.name ?? "";
    browsing.subscribed(subscription).then(
      () => onChanged(),
      (error: unknown) => {
        const reason = requestReason(error);
        setUnplaced({
          zh: `已订阅，但没有放进分类“${folderName}”：${reason}`,
          en: `Subscribed, but not put in the folder “${folderName}”: ${reason}`,
        });
      },
    );
  }

  return (
    <nav className="library" aria-label={say(LIST)}>
      {layout.width === "narrow" && (
        <div className="list-brand">
          <button
            ref={opener}
            className="sidebar-opener icon"
            aria-label={say(OPEN_SIDEBAR)}
            aria-expanded={layout.overlaid}
            title={say(OPEN_SIDEBAR)}
            onClick={(event) => layout.open(event.currentTarget)}
          >
            <Sign of="list" />
          </button>
          <h1>
            <Brand />
          </h1>
        </div>
      )}
      {pane === undefined && (
        <div className="list-head">
          <h2 ref={heading} tabIndex={-1} dir="auto" title={name}>
            {name}
          </h2>
          {listsItems && media !== "any" && (
            <span className="list-media">{say(MEDIA_CHOICE_NAMES[media])}</span>
          )}
          {listsItems && isRead && listedEntries.length > 0 && (
            <span className="list-count">{say(ITEMS)(listedEntries.length)}</span>
          )}
          {listsItems && inTrash && isRead && listedEntries.length > 0 && (
            <EmptyTrash
              itemIds={listedEntries.map((entry) => entry.id)}
              media={media}
              onEmptied={() => heading.current?.focus()}
            />
          )}
          {listsItems && !inTrash && <ListViewSwitch view={listView} onChoose={chooseListView} />}
          {subscribing && (
            <button className="quiet" onClick={browsing.stopSubscribing}>
              {say(CANCEL)}
            </button>
          )}
        </div>
      )}
      {listsItems && inTrash && (
        <div className="trash-views">
          <ListViewSwitch view={listView} onChoose={chooseListView} />
        </div>
      )}
      {subscribing ? (
        <div className="list-view">
          <SubscribeForm onSubscribed={onSubscribed} />
          {unplaced !== undefined && (
            <p className="status failed" role="alert">
              {say(unplaced)}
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
            {say(UNLISTED)(unread.map((list) => say(LIST_NAMES[list])).join(say(LISTS_APART)))}
            {unread.map((list) => failure(lists[list])).join(say(REASONS_APART))}
            <button onClick={() => unread.forEach((list) => lists[list].readNow())}>
              {say(RETRY)}
            </button>
          </p>
        </div>
      ) : pane !== undefined ? (
        // A subscription opened at another item reads again from that item's entry.
        <SubscriptionPane
          key={`${pane.subscriptionId}|${pane.sought ?? ""}`}
          subscriptionId={pane.subscriptionId}
          resting={resting}
          sought={pane.sought}
          again={pane.again}
          listed={paneListed}
          heading={heading}
          selected={selected}
          seen={seen}
          present={present}
          placer={placer}
          subscriptionTitles={subscriptionTitles}
          subscriptionFolders={subscriptionFolders}
          listView={listView}
          onChooseListView={chooseListView}
          freshOnly={
            freshOnly
              ? {
                  count:
                    freshLoaded.state === "ready"
                      ? freshEntries.length
                      : freshLoaded.state === "loading"
                        ? "reading"
                        : "unread",
                  list: (
                    <ItemList
                      entries={freshLoaded}
                      listed={freshEntries}
                      listKey={`${listKey}|new`}
                      importable={false}
                      importInto={undefined}
                      emptyText={say(NO_FRESH)}
                      interrupted={interrupted || unseen.interrupted}
                      refusal={refusal ?? unseen.refusal}
                      selected={selected}
                      seen={seen}
                      present={present}
                      subscriptionTitles={subscriptionTitles}
                      subscriptionFolders={subscriptionFolders}
                      placer={placer}
                      onImported={onImported}
                      onEmptied={() => heading.current?.focus()}
                      onRetry={unseen.loaded.state === "failed" ? unseen.readNow : onChanged}
                      onOpenFolder={(folderId) => browsing.select({ kind: "folder", folderId })}
                      view={listView}
                      resting={resting}
                    />
                  ),
                }
              : undefined
          }
          onView={(subscription) =>
            subscriptions.replace((before) => withSubscription(before, subscription))
          }
          onGone={browsing.left}
          onChanged={onChanged}
          onListAll={listAll}
        />
      ) : (
        <div className="list-view" ref={view}>
          {inTrash && <p className="trash-kept">{say(KEPT_THIRTY_DAYS)}</p>}
          {waiting ? (
            <p className="status">{say(OPENING)}</p>
          ) : (
            <ItemList
              entries={shownEntries}
              listed={listedEntries}
              listKey={listKey}
              importable={IMPORTABLE.has(selection.kind)}
              importInto={importInto}
              emptyText={emptyText(selection, media, say)}
              interrupted={inTrash ? trash.interrupted : interrupted}
              refusal={inTrash ? trash.refusal : refusal}
              selected={selected}
              seen={seen}
              present={subscriptions.loaded.state === "ready" ? present : undefined}
              subscriptionTitles={subscriptionTitles}
              subscriptionFolders={subscriptionFolders}
              placer={placer}
              onImported={onImported}
              onEmptied={() => heading.current?.focus()}
              onRetry={inTrash ? trash.readNow : onChanged}
              onOpenFolder={(folderId) => browsing.select({ kind: "folder", folderId })}
              now={inTrash ? now : undefined}
              view={listView}
              resting={resting}
            />
          )}
        </div>
      )}
    </nav>
  );
}
