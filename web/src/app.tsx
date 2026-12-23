import {
  Component,
  useEffect,
  useRef,
  useState,
  type ReactElement,
  type ReactNode,
} from "react";
import { ComparisonProvider } from "./comparisonpanel";
import { useVisitor, useVisitorAsked } from "./account";
import {
  isUnanswered,
  listItems,
  readAgain,
  readDocument,
  readEntry,
  readRevisionDocument,
  seeItem,
  type Account,
  type Folder,
  type ItemDocument,
  type ItemEntry,
  type ItemRevisions,
  type Revision,
  type Subscription,
} from "./client";
import { AddPanel } from "./addpanel";
import { onOriginalChanged } from "./archive";
import { ArrivedPages } from "./arrival";
import { EndedNotice } from "./endednotice";
import { OPENING, SETTINGS_PAGE } from "./commonwords";
import { fetchFormulaSetting, formulasReadyFor } from "./formula";
import { fetchRenderer } from "./pages";
import { ImportLayer } from "./importlayer";
import { ListColumn } from "./listcolumn";
import {
  addressLink,
  addressOf,
  itemLink,
  linkOf,
  notesScopeAddress,
  readScopeAddress,
  SETTINGS_LINK,
  subscriptionsScopeAddress,
  useAddress,
  type Address,
  type NotesPlace,
  type NotesScope,
  type ReadPlace,
  type SettingsGroup,
  type Space,
  type SubscriptionsPlace,
  type SubscriptionsScope,
} from "./links";
import { LIST_INTERVAL_MS, reasonOf, useWatched, type Loaded, type Watched } from "./loading";
import { InSight } from "./menu";
import { useNotebookAsked } from "./notebook";
import { unbornNote } from "./notekeeping";
import { openKeptNote } from "./notelist";
import { NotesNav, NotesSpace, notesScopeName } from "./notesspace";
import { readKeptLastNoted } from "./notes";
import { isBeingRead } from "./entry";
import { useRevisions } from "./itemrevisions";
import { useItemHead } from "./markcontrols";
import { useBrowsing, type Browsing } from "./browsing";
import { usePreferencesKept } from "./preferences";
import {
  HOME_LINKS,
  LayerInSight,
  PhoneHome,
  PhoneLayersProvider,
  TabBar,
  tabName,
  useLayerScrollKept,
  type Above,
  type Layer,
  type PhoneLayers,
} from "./phone";
import { ReaderPane } from "./readerpane";
import { ReadItem, type ReadEntry } from "./reading";
import { deletesForGood, tellSeen, useMarksHeard } from "./readingmarks";
import { EarlierLine, NOT_REREADING, type Rereading, type Revising } from "./revisions";
import type { Seat } from "./seat";
import { SettingsHome, SettingsPage, useSettingsGroups } from "./settingspage";
import { useKeyboardLanding } from "./spacelanding";
import { SeatingProvider, SideColumn, useCannotShow, useSeating } from "./side";
import { SideFoldProvider } from "./sidefold";
import { ReadingHome, Sidebar } from "./sidebar";
import { useSidebarLayout } from "./sidebarlayout";
import { keyOf, sameSelection, selectionName, type Selection } from "./sidebarselection";
import {
  moveSpace,
  notesListAddress,
  notesPlace,
  readingPlace,
  readingPlaceNow,
  readKeptPlaces,
  spaceShown,
  subscriptionsListAddress,
  subscriptionsPlace,
  useKeptPlaces,
  useKeptSettings,
  useLastSpace,
  type NotesState,
  type Page,
  type Places,
  type SubscriptionsState,
} from "./spaces";
import { stepInto, useUnaddressed, type Unaddressed } from "./stepping";
import { isFailing } from "./subscriptionscope";
import {
  SubscriptionsNav,
  SubscriptionsSpace,
  subscriptionsScopeName,
} from "./subscriptionsspace";
import {
  useRememberedNotesScope,
  useRememberedSubscriptionsScope,
} from "./remembered";
import { ServiceUnanswered } from "./serviceunanswered";
import { SignInPage } from "./signinpage";
import { UndoLine } from "./undoline";
import { PDF_MEDIA_TYPE } from "./views";
import { WelcomePage } from "./welcomepage";
import { useOneColumn } from "./windowwidth";
import { useWords, type Say, type Words } from "./words";
import "./spaces.css";

const STILL_READING: Words = {
  zh: "这一篇还在读取，读完后才能打开这段引文。",
  en: "This item is still being read. The citation opens once it has been read.",
};
const READING_FAILED: Words = {
  zh: "这一篇读取失败，打不开这段引文。",
  en: "This item could not be read, so the citation cannot be opened.",
};
const SHOWING_FAILED: Words = { zh: "显示出错：", en: "This could not be shown: " };
const OPEN_CURRENT: Words = { zh: "打开现在的版本", en: "Open the current revision" };
const REVISIONS_UNREAD: Words<(reason: string) => string> = {
  zh: (reason) => `读不到这一篇的版本：${reason}`,
  en: (reason) => `The revisions of this item could not be read: ${reason}`,
};
const NO_SUCH_REVISION: Words<(number: number) => string> = {
  zh: (number) => `这一篇没有第 ${number} 次读取的版本。`,
  en: (number) => `This item has no Revision ${number}.`,
};
const DOCUMENT_UNOPENED: Words<(reason: string) => string> = {
  zh: (reason) => `打不开这一篇的原文：${reason}`,
  en: (reason) => `The source of this item could not be opened: ${reason}`,
};
const REVISION_UNOPENED: Words<(number: number, reason: string) => string> = {
  zh: (number, reason) => `打不开第 ${number} 次读取的版本：${reason}`,
  en: (number, reason) => `Revision ${number} could not be opened: ${reason}`,
};
const ITEM_UNOPENED: Words<(reason: string) => string> = {
  zh: (reason) => `打不开这一篇：${reason}`,
  en: (reason) => `This item could not be opened: ${reason}`,
};
const READING: Words = {
  zh: "正在读取，PDF 和录音可能需要几分钟…",
  en: "Reading. A PDF or a recording may take a few minutes…",
};
const UNREAD: Words = { zh: "读取失败：", en: "Reading failed: " };
const NOTHING_OPEN: Words = {
  zh: "用「＋ 添加」加一篇，或从左侧打开一篇。",
  en: "Add an item with “+ Add”, or open one on the left.",
};
// The name of the reading tab's ＋ on the phone, which opens the import.
const IMPORT_ONE: Words = { zh: "导入一篇", en: "Import an item" };

// What the reader says where it has no item to show, or where it shows no more of the item open
// than its head.
function Notice({
  failed,
  bar,
  underBar,
  children,
}: {
  failed: boolean;
  bar?: ReactNode;
  underBar?: ReactNode;
  children: ReactNode;
}) {
  return (
    <ReaderPane bar={bar} underBar={underBar}>
      <p className={failed ? "status failed" : "status"}>{children}</p>
    </ReaderPane>
  );
}

// An item not read yet, or whose reading failed: what the reader says of it, under the head that
// marks it and moves it to the trash, or says it is there; a PDF read for the first time is shown
// as it arrived while it is read.
function UnreadPane({
  entry,
  attempt,
}: {
  entry: ItemEntry;
  attempt: Extract<ItemEntry["reading"], { kind: "unread" }>["attempt"];
}) {
  const say = useWords();
  const head = useItemHead(entry);
  switch (attempt.kind) {
    case "underway":
      return attempt.arrival?.media_type === PDF_MEDIA_TYPE ? (
        <ArrivedPages itemId={entry.id} bar={head.controls} underBar={head.trashBar} />
      ) : (
        <Notice failed={false} bar={head.controls} underBar={head.trashBar}>
          {say(READING)}
        </Notice>
      );
    case "failed":
      return (
        <Notice failed bar={head.controls} underBar={head.trashBar}>
          {say(UNREAD)}
          {attempt.reason}
        </Notice>
      );
  }
}

function ShowingFailed({ reason }: { reason: string }) {
  const say = useWords();
  return (
    <Notice failed>
      {say(SHOWING_FAILED)}
      {reason}
    </Notice>
  );
}

// A view of an item that fails while it is on show is replaced by the reason, and the rest of
// the page stays in use.
class PaneBoundary extends Component<{ children: ReactNode }, { reason: string | undefined }> {
  state: { reason: string | undefined } = { reason: undefined };

  static getDerivedStateFromError(error: unknown): { reason: string } {
    return { reason: reasonOf(error) };
  }

  render(): ReactNode {
    return this.state.reason === undefined ? (
      this.props.children
    ) : (
      <ShowingFailed reason={this.state.reason} />
    );
  }
}

// A revision of the item that cannot be shown, said in the reader's place and to the column,
// with the way to what the item holds now.
function UnshownRevision({ itemId, reason }: { itemId: string; reason: string }) {
  const say = useWords();
  useCannotShow(itemId, reason);
  return (
    <Notice failed>
      {reason} <a href={itemLink(itemId)}>{say(OPEN_CURRENT)}</a>
    </Notice>
  );
}

// What a link opens of a read item: the document the item holds now, which its plain link and
// the link of the revision that holds it both open; an earlier revision; a revision that cannot
// be shown; or nothing yet, while the revisions the link names a number of are read.
type Shown =
  | { kind: "holding"; document: string; link: string }
  | { kind: "earlier"; earlier: Revision; link: string };
type Wanted = Shown | { kind: "unshown"; reason: string } | { kind: "pending" };

function wantedOf(
  entry: ReadEntry,
  revision: number | undefined,
  revisions: Loaded<ItemRevisions>,
  say: Say,
): Wanted {
  const link = linkOf({ itemId: entry.id, revision });
  const holding: Wanted = { kind: "holding", document: entry.reading.document, link };
  if (revision === undefined) {
    return holding;
  }
  switch (revisions.state) {
    case "loading":
      return { kind: "pending" };
    case "failed":
      return { kind: "unshown", reason: say(REVISIONS_UNREAD)(revisions.reason) };
    case "ready":
      break;
  }
  const named = revisions.value.revisions.find((held) => held.number === revision);
  if (named === undefined) {
    return { kind: "unshown", reason: say(NO_SUCH_REVISION)(revision) };
  }
  if (named.document === entry.reading.document) {
    return holding;
  }
  return { kind: "earlier", earlier: named, link };
}

function shownKey(shown: Shown): string {
  return shown.kind === "holding"
    ? `holding:${shown.document}`
    : `earlier:${shown.earlier.number}:${shown.earlier.document}`;
}

function shownDocument(shown: Shown): string {
  return shown.kind === "holding" ? shown.document : shown.earlier.document;
}

// A document of the item that the reader has opened, which of the item's documents it is, and
// the document the item held when it was opened.
type Opened = { shown: Shown; itemDocument: ItemDocument; holding: string };

// Why a document of the item, the one it holds or that of an earlier revision, could not be
// opened.
type Unopened = { key: string; revision: number | undefined; reason: string };

// The reader of a read item. A document of another revision, or the document the item comes
// to hold after a new reading, the same one included, is loaded while the reader on show
// stays, so that the column beside it never sees the reader gone: the seat changes its
// document and the document the item holds together, when the new one is on show. Meanwhile
// the reader already lists the revisions there are now, and names the document on show by its
// place among them. A reader opened by one link and shown again by another link to the same
// document, such as the plain link and that of the revision the item holds now, is seated
// again with the link the window is at, for a passage awaited there.
function DocumentPane({
  entry,
  wanted,
  revising,
}: {
  entry: ReadEntry;
  wanted: Shown | undefined;
  revising: Omit<Revising, "shownDocument" | "earlier">;
}) {
  const say = useWords();
  const [opened, setOpened] = useState<Opened>();
  const [failed, setFailed] = useState<Unopened>();
  const key = wanted === undefined ? undefined : shownKey(wanted);
  // A reading that settles into the document on show, as one of a page whose text is unchanged,
  // may have given figures of it the pictures they lacked, so the document is loaded again once
  // a reading settles; while one is under way, the document on show stays.
  const underway = entry.reading.attempt.kind === "underway";
  useEffect(() => {
    const onShow = opened !== undefined && shownKey(opened.shown) === key;
    if (wanted === undefined) {
      return undefined;
    }
    // A release or restore leaves the reader, notes and conversation mounted.
    // An older document response still on its way must respect that change too.
    let archive: string | null | undefined;
    const stop = onOriginalChanged((itemId, document, address) => {
      if (itemId !== entry.id || document !== shownDocument(wanted)) return;
      archive = address;
      setOpened((before) =>
        before?.itemDocument.id === document
          ? { ...before, itemDocument: { ...before.itemDocument, archive_url: address } }
          : before,
      );
    });
    if (underway && onShow) return stop;
    let current = true;
    const holding = entry.reading.document;
    // A PDF's pages are drawn by pdf.js, and a paper often holds formulas, so both are fetched
    // as its document is, not after it. A failure is told by the pages.
    if (entry.media === "pdf") {
      fetchRenderer().catch(() => undefined);
      void fetchFormulaSetting();
    }
    const loading = (
      wanted.kind === "holding"
        ? readDocument(entry.id)
        : readRevisionDocument(entry.id, wanted.earlier.number)
    ).then(async (itemDocument) => {
      await formulasReadyFor(itemDocument);
      return itemDocument;
    });
    loading.then(
      (itemDocument) => {
        if (!current) return;
        if (archive !== undefined && itemDocument.id === shownDocument(wanted)) {
          itemDocument = { ...itemDocument, archive_url: archive };
        }
        setOpened({ shown: wanted, itemDocument, holding });
      },
      (error: unknown) =>
        current &&
        setFailed({
          key: shownKey(wanted),
          revision: wanted.kind === "holding" ? undefined : wanted.earlier.number,
          reason: reasonOf(error),
        }),
    );
    return () => {
      current = false;
      stop();
    };
  }, [entry.id, key, underway]);
  const failure =
    failed === undefined || failed.key !== key
      ? undefined
      : failed.revision === undefined
        ? say(DOCUMENT_UNOPENED)(failed.reason)
        : say(REVISION_UNOPENED)(failed.revision, failed.reason);
  useCannotShow(entry.id, failure);
  if (failure !== undefined) {
    return <Notice failed>{failure}</Notice>;
  }
  if (opened === undefined) {
    return <Notice failed={false}>{say(OPENING)}</Notice>;
  }
  const { shown, itemDocument, holding } = opened;
  const link =
    wanted !== undefined && shownKey(wanted) === shownKey(shown) ? wanted.link : shown.link;
  return (
    <ReadItem
      key={shownKey(shown)}
      entry={entry}
      itemDocument={itemDocument}
      revision={
        shown.kind === "holding"
          ? { kind: "holding" }
          : {
              kind: "earlier",
              holding,
              line: <EarlierLine earlier={shown.earlier} />,
            }
      }
      link={link}
      revising={{
        ...revising,
        shownDocument: shownDocument(shown),
        earlier: shown.kind === "earlier",
      }}
    />
  );
}

// Where a reading of the item stands when the reader opens it: one found under way is watched
// as one the reader started, though what the item held before it is told only as far as the
// revisions read meanwhile tell it.
function rereadingAtOpening(reading: ReadEntry["reading"]): Rereading {
  return reading.attempt.kind === "underway"
    ? { state: "reading", before: reading.document, known: undefined }
    : NOT_REREADING;
}

// A read item, with its revisions and a reading of it the reader may start. The revisions are
// read again whenever the item comes to hold another document or a reading of it settles.
function ReadPane({
  entry,
  revision,
  interrupted,
  onWatch,
}: {
  entry: ReadEntry;
  revision: number | undefined;
  interrupted: boolean;
  onWatch: (entry: ItemEntry) => void;
}) {
  const say = useWords();
  const { reading } = entry;
  const revisions = useRevisions(entry.id, `${reading.document}:${reading.attempt.kind}`);
  const [rereading, setRereading] = useState<Rereading>(() => rereadingAtOpening(reading));

  // A reading found under way learns the revisions there were before it, once they are read.
  useEffect(() => {
    if (
      rereading.state === "reading" &&
      rereading.known === undefined &&
      reading.attempt.kind === "underway" &&
      revisions.state === "ready"
    ) {
      setRereading({ ...rereading, known: revisions.value.revisions.map((held) => held.document) });
    }
  }, [rereading, reading, revisions]);

  // A reading that has settled is told once; the reader shows what the item holds now, even
  // where an earlier revision was on show.
  useEffect(() => {
    if (rereading.state !== "reading" || reading.attempt.kind === "underway") {
      return;
    }
    if (reading.attempt.kind === "failed") {
      setRereading(NOT_REREADING);
      return;
    }
    setRereading({ ...rereading, state: "settled", after: reading.document });
    const place = readingPlaceNow();
    if (place.kind === "item" && place.revision !== undefined) {
      moveSpace(
        { page: "read", place: { kind: "item", itemId: entry.id, revision: undefined } },
        "push",
      );
    }
  }, [rereading, reading]);

  async function startReading() {
    const before = reading.document;
    const known =
      revisions.state === "ready"
        ? revisions.value.revisions.map((held) => held.document)
        : undefined;
    setRereading({ state: "asking" });
    try {
      const started = await readAgain(entry.id);
      setRereading({ state: "reading", before, known });
      onWatch(started);
    } catch (error) {
      setRereading({ state: "refused", reason: reasonOf(error) });
    }
  }

  const wanted = wantedOf(entry, revision, revisions, say);
  if (wanted.kind === "unshown") {
    return <UnshownRevision itemId={entry.id} reason={wanted.reason} />;
  }
  return (
    <DocumentPane
      entry={entry}
      wanted={wanted.kind === "pending" ? undefined : wanted}
      revising={{
        itemId: entry.id,
        revisions,
        underway: reading.attempt.kind === "underway",
        interrupted,
        rereading,
        onReadAgain: () => void startReading(),
        onTold: () => setRereading(NOT_REREADING),
      }}
    />
  );
}

// Why an item, as far as it is loaded, cannot be shown; nothing while it may yet be.
function unshownReason(entry: Loaded<ItemEntry>, say: Say): string | undefined {
  if (entry.state === "failed") {
    return say(ITEM_UNOPENED)(entry.reason);
  }
  if (entry.state === "loading" || entry.value.reading.kind === "read") {
    return undefined;
  }
  return say(entry.value.reading.attempt.kind === "failed" ? READING_FAILED : STILL_READING);
}

function ItemPane({
  itemId,
  revision,
  onReading,
}: {
  itemId: string;
  revision: number | undefined;
  onReading: () => void;
}) {
  const say = useWords();
  const {
    loaded: entry,
    interrupted,
    watchFrom,
    replace,
  } = useWatched(() => readEntry(itemId), itemId, isBeingRead);
  useCannotShow(itemId, unshownReason(entry, say));
  // The item as a change of its marks or the trash, or its seeing, left it; deleted for good, the
  // reader goes to the trash's list, where it was.
  useMarksHeard((change) => {
    if ((change.kind === "changed" || change.kind === "seen") && change.entry.id === itemId) {
      replace(() => change.entry);
    } else if (deletesForGood(change, itemId)) {
      moveSpace(readScopeAddress({ kind: "trash" }), "replace");
    } else if (change.kind === "deletedEach") {
      // The item left in the trash may have been restored and moved back with a new reading.
      const kept = change.stayed.find((item) => item.id === itemId);
      if (kept !== undefined) {
        replace(() => kept);
      }
    }
  });
  if (entry.state === "loading") {
    return <Notice failed={false}>{say(OPENING)}</Notice>;
  }
  if (entry.state === "failed") {
    return <Notice failed>{entry.reason}</Notice>;
  }
  const { reading } = entry.value;
  if (reading.kind === "read") {
    return (
      <ReadPane
        entry={{ ...entry.value, reading }}
        revision={revision}
        interrupted={interrupted}
        onWatch={(started) => {
          watchFrom(started);
          onReading();
        }}
      />
    );
  }
  return <UnreadPane entry={entry.value} attempt={reading.attempt} />;
}

// Tells the service, once for each item, when a read item's document is first on show in the
// reader, which seats only a document; an item the list says was seen already is not told again.
// What the service answers is put in the list and in the reader at once, and the items told are
// handed to the list column, for what it shows as new to change with it. An item told that the
// service holds unseen again, as one restored from the trash, is shown so, and is told again the
// next time it is on show.
function useSeeing(seated: Seat | undefined, entries: Watched<ItemEntry[]>): ReadonlySet<string> {
  const [seen, setSeen] = useState<ReadonlySet<string>>(new Set());
  const told = useRef(new Set<string>());
  const { loaded, answer } = entries;
  useMarksHeard((change) => {
    if (change.kind !== "changed" || change.entry.seen !== null) {
      return;
    }
    const { id } = change.entry;
    told.current.delete(id);
    setSeen((before) => {
      if (!before.has(id)) {
        return before;
      }
      const after = new Set(before);
      after.delete(id);
      return after;
    });
  });
  useEffect(() => {
    if (seated === undefined || told.current.has(seated.itemId)) {
      return;
    }
    const { itemId } = seated;
    const listed =
      loaded.state === "ready" ? loaded.value.find((entry) => entry.id === itemId) : undefined;
    if (listed !== undefined && listed.seen !== null) {
      return;
    }
    told.current.add(itemId);
    seeItem(itemId).then(
      (entry) => {
        answer((before) => before.map((held) => (held.id === entry.id ? entry : held)));
        tellSeen(entry);
        setSeen((before) => new Set(before).add(itemId));
      },
      // Not told this time; the next time the item is on show, it is told again.
      () => told.current.delete(itemId),
    );
  }, [seated?.itemId, seated?.life]);
  return seen;
}

// The scope an address of the reading space names, if it names one.
function readScopeNamed(place: ReadPlace): Selection | undefined {
  switch (place.kind) {
    case "scope":
      return place.scope;
    case "fresh":
      return { kind: "subscription", subscriptionId: place.subscriptionId };
    default:
      return undefined;
  }
}

// The scope a place of the notes or the subscriptions space names, if it names one: a computer
// shows the space at its own address under its scope of every note or subscription, which a phone
// shows as a list of its own, under the address that names it.
function scopeOfPlace<Scope>(
  place: { kind: "none" } | { kind: "scope"; scope: Scope } | { kind: "note" | "subscription" },
  phone: boolean,
  all: Scope,
): Scope | undefined {
  if (place.kind === "scope") {
    return place.scope;
  }
  return place.kind === "none" && !phone ? all : undefined;
}

const EVERY_NOTE: NotesScope = { kind: "all" };
const EVERY_SUBSCRIPTION: SubscriptionsScope = { kind: "all" };

function notesScopeOf(place: NotesPlace | undefined, phone: boolean): NotesScope | undefined {
  return place === undefined ? undefined : scopeOfPlace(place, phone, EVERY_NOTE);
}

function subscriptionsScopeOf(
  place: SubscriptionsPlace | undefined,
  phone: boolean,
): SubscriptionsScope | undefined {
  return place === undefined ? undefined : scopeOfPlace(place, phone, EVERY_SUBSCRIPTION);
}

// The scope the place of the notes space names, where the window is at it or it was kept, if it
// names one; and that of the subscriptions space.
function notesScopeNamed(window: Address, kept: Places, phone: boolean): NotesScope | undefined {
  return notesScopeOf(window.page === "notes" ? window.place : kept.notes, phone);
}

function subscriptionsScopeNamed(
  window: Address,
  kept: Places,
  phone: boolean,
): SubscriptionsScope | undefined {
  return subscriptionsScopeOf(
    window.page === "subscriptions" ? window.place : kept.subscriptions,
    phone,
  );
}

// The spaces drawn so far, the one on show among them: a space is drawn the first time it is
// shown, and stays drawn, while another space or the settings page is on show too.
function useDrawn(shown: Space | undefined): ReadonlySet<Space> {
  const [drawn, setDrawn] = useState<ReadonlySet<Space>>(() => new Set(shown ? [shown] : []));
  if (shown === undefined || drawn.has(shown)) {
    return drawn;
  }
  const more = new Set(drawn).add(shown);
  setDrawn(more);
  return more;
}

// Whether the settings page stays drawn while a space is on show: on the phone, where it is a tab
// and keeps its place as the spaces do, once it was shown; on a computer it is drawn only while the
// window is at it.
function useSettingsDrawn(phone: boolean, page: Page): boolean {
  const [drawn, setDrawn] = useState(page === "settings");
  if (page === "settings" && !drawn) {
    setDrawn(true);
    return true;
  }
  return page === "settings" || (phone && drawn);
}

// The list of the reading space an item stands over on the phone, where ‹ leads from it: the list
// the window was at last in the space while the sidebar's selection is still its own, or the new
// items of the subscription selected where those were listed alone; else the selection's list,
// which for an item opened cold is the list the tab keeps, or 全部.
function useReadList(read: ReadPlace, selection: Selection): ReadPlace {
  const last = useRef<ReadPlace>(undefined);
  if (read.kind === "scope" || read.kind === "fresh") {
    last.current = read;
  }
  const at = last.current;
  return at?.kind === "fresh" &&
    selection.kind === "subscription" &&
    selection.subscriptionId === at.subscriptionId
    ? at
    : { kind: "scope", scope: selection };
}

// The name of a list of the reading space: its subscription's, its folder's or its own.
function readListName(selection: Selection, browsing: Browsing, say: Say): string {
  const { folders, subscriptions } = browsing;
  if (selection.kind === "subscription" && subscriptions.loaded.state === "ready") {
    const title = subscriptions.loaded.value.find(
      (subscription) => subscription.id === selection.subscriptionId,
    )?.title;
    if (title !== undefined) {
      return title;
    }
  }
  const folderMap = new Map(
    (folders.loaded.state === "ready" ? folders.loaded.value : []).map((folder) => [
      folder.id,
      folder,
    ]),
  );
  return selectionName(selection, folderMap, say);
}

// The layer each tab is at on the phone, by where it stands: its first at its own address, its
// second at a scope, its third at what is open; the layer of its own a step without an address
// shows, of the tab the window is at.
function readLayer(place: ReadPlace, unaddressed: Unaddressed | undefined): Layer {
  switch (place.kind) {
    case "none":
      return unaddressed === "import" || unaddressed === "subscribe" ? "add" : 1;
    case "item":
      return 3;
    default:
      return 2;
  }
}

function notesLayer(place: NotesPlace, unaddressed: Unaddressed | undefined): Layer {
  if (unaddressed === "note") {
    return 3;
  }
  return place.kind === "none" ? 1 : place.kind === "scope" ? 2 : 3;
}

function subscriptionsLayer(place: SubscriptionsPlace, unaddressed: Unaddressed | undefined): Layer {
  if (unaddressed === "subscribe") {
    return "add";
  }
  return place.kind === "none" ? 1 : place.kind === "scope" ? 2 : 3;
}

// The group of the settings page the settings tab stands at: the window's, while it is at the
// page, else the one the tab was left at, where the page shows that group to whom it is for; an
// address of a group it does not show, as of the invite codes to an account not the admin's,
// stands at the page's top, the settings tab's first layer on the phone.
function settingsGroupOf(
  window: Address,
  keptLink: string,
  shown: readonly SettingsGroup[],
): SettingsGroup | undefined {
  const at = window.page === "settings" ? window : addressOf(keptLink);
  const group = at.page === "settings" ? at.group : undefined;
  return group !== undefined && shown.includes(group) ? group : undefined;
}

// Whether the last check of a subscription failed, as the switch and the rail tell it: of one
// that the subscriptions space's 检查失败 lists, which leaves out one that is paused.
function anyCheckFailed(subscriptions: Watched<Subscription[]>): boolean {
  const loaded = subscriptions.loaded;
  return loaded.state === "ready" && loaded.value.some(isFailing);
}

// Each space's scope and its address go together. An address that names a scope, as one the window
// goes back to, selects it in its space; a scope selected, by a press or by the app, takes the
// place of the scope the space's address names, without a step of its own, and leaves an address
// that names something open as it is. On the phone a tab's own address names no scope.
function useScopesFollowed({
  phone,
  address,
  read,
  browsing,
  notes,
  notesScope,
  keepNotesScope,
  subscriptions,
  subscriptionsScope,
  keepSubscriptionsScope,
}: {
  phone: boolean;
  address: Address;
  read: ReadPlace;
  browsing: Browsing;
  notes: NotesPlace;
  notesScope: NotesScope;
  keepNotesScope: (scope: NotesScope) => void;
  subscriptions: SubscriptionsPlace;
  subscriptionsScope: SubscriptionsScope;
  keepSubscriptionsScope: (scope: SubscriptionsScope) => void;
}): void {
  const notesKey = addressLink(notesScopeAddress(notesScope));
  const subscriptionsKey = addressLink(subscriptionsScopeAddress(subscriptionsScope));
  const notesNamed = notesScopeOf(notes, phone);
  const subscriptionsNamed = subscriptionsScopeOf(subscriptions, phone);
  useEffect(() => {
    if (address.page === "read") {
      const named = readScopeNamed(address.place);
      if (named !== undefined && !sameSelection(named, browsing.selection)) {
        browsing.select(named);
      }
    } else if (
      address.page === "notes" &&
      notesNamed !== undefined &&
      addressLink(notesScopeAddress(notesNamed)) !== notesKey
    ) {
      keepNotesScope(notesNamed);
    } else if (
      address.page === "subscriptions" &&
      subscriptionsNamed !== undefined &&
      addressLink(subscriptionsScopeAddress(subscriptionsNamed)) !== subscriptionsKey
    ) {
      keepSubscriptionsScope(subscriptionsNamed);
    }
  }, [address]);

  useEffect(() => {
    const named = readScopeNamed(read);
    if (named !== undefined && !sameSelection(named, browsing.selection)) {
      moveSpace(readScopeAddress(browsing.selection), "replace");
    }
  }, [keyOf(browsing.selection)]);

  useEffect(() => {
    if (
      notesNamed !== undefined &&
      addressLink(notesScopeAddress(notesNamed)) !== notesKey
    ) {
      moveSpace(notesListAddress(notesScope), "replace");
    }
  }, [notesKey]);

  useEffect(() => {
    if (
      subscriptionsNamed !== undefined &&
      addressLink(subscriptionsScopeAddress(subscriptionsNamed)) !== subscriptionsKey
    ) {
      moveSpace(subscriptionsListAddress(subscriptionsScope), "replace");
    }
  }, [subscriptionsKey]);
}

// Whether a scope of the notes or the subscriptions space stands, of the folders read: one that
// names a folder stands while that folder is there.
function standsAmong(scope: NotesScope | SubscriptionsScope, folders: Folder[]): boolean {
  return scope.kind !== "folder" || folders.some((folder) => folder.id === scope.folderId);
}

// A scope of the notes or the subscriptions space that names a folder no longer there, as one
// dissolved here or in another window, or one that never was, gives way to the space's every-note
// or every-subscription scope once the folders are read, as the reading space's selection gives
// way to every item: so does the scope the browser keeps, and the address that names it, in its
// place, and the space's place the tab keeps (useScopesFollowed).
function useScopesStanding({
  folders,
  notesScope,
  keepNotesScope,
  subscriptionsScope,
  keepSubscriptionsScope,
}: {
  folders: Watched<Folder[]>;
  notesScope: NotesScope;
  keepNotesScope: (scope: NotesScope) => void;
  subscriptionsScope: SubscriptionsScope;
  keepSubscriptionsScope: (scope: SubscriptionsScope) => void;
}): void {
  const loaded = folders.loaded;
  const notesKey = addressLink(notesScopeAddress(notesScope));
  const subscriptionsKey = addressLink(subscriptionsScopeAddress(subscriptionsScope));
  useEffect(() => {
    if (loaded.state !== "ready") {
      return;
    }
    if (!standsAmong(notesScope, loaded.value)) {
      keepNotesScope({ kind: "all" });
    }
    if (!standsAmong(subscriptionsScope, loaded.value)) {
      keepSubscriptionsScope({ kind: "all" });
    }
  }, [loaded, notesKey, subscriptionsKey]);
}

// A space drawn, or the settings page: on show, or out of sight and reach while another is, with
// the popups opened in it closed. On the phone it is a tab, and tells the panes drawn in it the
// layer on show and where ‹ leads.
function SpaceRegion({
  space,
  shown,
  layers,
  children,
}: {
  space: Page;
  shown: Page;
  layers: PhoneLayers | undefined;
  children: ReactNode;
}) {
  return (
    <div
      className="space"
      data-space={space}
      data-shown={space === shown}
      data-layer={layers?.layer}
      inert={space !== shown}
    >
      <PhoneLayersProvider value={layers}>
        <InSight value={space === shown}>{children}</InSight>
      </PhoneLayersProvider>
    </div>
  );
}

// The sidebar, and right of it each space drawn so far, the one the window is at on show, or over
// them all the settings page while the window is at it. The state of browsing the library is read
// here, above the spaces, once: the reading space's sidebar and list column share it with the other
// spaces, and it is kept while they switch. The reader and the column beside it are made by the app
// and stand here as they are, so that a press in the sidebar or in a list draws neither again. On
// the phone the tab bar stands in the sidebar's place, each space and the settings page are a tab,
// and each tab shows one of its layers (phone.tsx): its first, what the sidebar holds, and the
// settings page as a tab stays drawn as the spaces do.
function Spaces({
  address,
  kept,
  entries,
  seen,
  selected,
  reader,
  side,
  onImported,
}: {
  address: Address;
  kept: Places;
  entries: Watched<ItemEntry[]>;
  seen: ReadonlySet<string>;
  selected: string | undefined;
  reader: ReactElement;
  side: ReactElement;
  onImported: (entry: ItemEntry) => void;
}) {
  const say = useWords();
  const phone = useOneColumn();
  const page = address.page;
  const shown = spaceShown(address);
  const last = useLastSpace();
  const read = readingPlace(address, kept);
  const [openedAtStart] = useState(selected);
  const [readNamed] = useState(() => readScopeNamed(read));
  const browsing = useBrowsing(entries, seen, openedAtStart, readNamed);
  const layout = useSidebarLayout();
  const [notesNamed] = useState(() => notesScopeNamed(address, kept, phone));
  const [notesScope, keepNotesScope] = useRememberedNotesScope(notesNamed);
  const [subscriptionsNamed] = useState(() => subscriptionsScopeNamed(address, kept, phone));
  const [subscriptionsScope, keepSubscriptionsScope] =
    useRememberedSubscriptionsScope(subscriptionsNamed);
  const notes = notesPlace(address, kept, notesScope);
  const subscriptions = subscriptionsPlace(address, kept, subscriptionsScope);
  const drawn = useDrawn(shown);
  const settingsDrawn = useSettingsDrawn(phone, page);
  const keptSettings = useKeptSettings();
  const settingsGroup = settingsGroupOf(address, keptSettings, useSettingsGroups());
  const unaddressed = useUnaddressed();
  const readList = useReadList(read, browsing.selection);
  const folderList = browsing.folders.loaded.state === "ready" ? browsing.folders.loaded.value : [];
  const atLayer: Record<Page, Layer> = {
    read: readLayer(read, page === "read" ? unaddressed : undefined),
    notes: notesLayer(notes, page === "notes" ? unaddressed : undefined),
    subscriptions: subscriptionsLayer(
      subscriptions,
      page === "subscriptions" ? unaddressed : undefined,
    ),
    settings: settingsGroup === undefined ? 1 : 2,
  };
  useLayerScrollKept(phone, page, atLayer[page], `${addressLink(address)}|${unaddressed ?? ""}`);
  useKeyboardLanding(page, selected, phone ? atLayer[page] : undefined);
  useScopesFollowed({
    phone,
    address,
    read,
    browsing,
    notes,
    notesScope,
    keepNotesScope,
    subscriptions,
    subscriptionsScope,
    keepSubscriptionsScope,
  });
  useScopesStanding({
    folders: browsing.folders,
    notesScope,
    keepNotesScope,
    subscriptionsScope,
    keepSubscriptionsScope,
  });

  // A scope chosen in the sidebar laid over the page closes it, as a selection does.
  function closing<Scope>(keep: (scope: Scope) => void): (scope: Scope) => void {
    return (scope) => {
      keep(scope);
      if (layout.overlaid) {
        layout.close();
      }
    };
  }

  // The layers of a tab on the phone, and where ‹ leads from them: from its second layer and from
  // a layer of its own to its first, and from its third to the list under it.
  function layersOf(tab: Page, list: Above): PhoneLayers | undefined {
    return phone
      ? { layer: atLayer[tab], home: { link: HOME_LINKS[tab], name: say(tabName(tab)) }, list }
      : undefined;
  }

  // A row chosen on the reading tab's first layer opens its list, a step further in.
  function readFrom(chosen: Selection) {
    browsing.select(chosen);
    moveSpace(readScopeAddress(chosen), "push");
  }

  const notesState: NotesState = {
    shown: shown === "notes",
    scope: notesScope,
    select: closing(keepNotesScope),
    open: notes.kind === "note" ? notes.noteId : undefined,
  };
  const subscriptionsState: SubscriptionsState = {
    shown: shown === "subscriptions",
    scope: subscriptionsScope,
    select: closing(keepSubscriptionsScope),
    open: subscriptions.kind === "subscription" ? subscriptions.subscriptionId : undefined,
  };
  const links = {
    read: addressLink({ page: "read", place: read }),
    notes: addressLink({ page: "notes", place: notes }),
    subscriptions: addressLink({ page: "subscriptions", place: subscriptions }),
  };
  const status = { fresh: browsing.tally.fresh, failed: anyCheckFailed(browsing.subscriptions) };

  // What this page does to an item's marks or the trash is in the library's list at once: an item
  // moved to the trash leaves it, and one restored comes back, read again for its place. The
  // subscriptions are read again for their counts of new items, as marking an item sees it.
  useMarksHeard((change) => {
    if (change.kind !== "changed") {
      return;
    }
    const { entry } = change;
    const listed =
      entries.loaded.state === "ready" &&
      entries.loaded.value.some((held) => held.id === entry.id);
    if (entry.trash !== null) {
      entries.replace((before) => before.filter((held) => held.id !== entry.id));
    } else if (listed) {
      entries.replace((before) => before.map((held) => (held.id === entry.id ? entry : held)));
    } else {
      entries.answer((before) => [entry, ...before]);
    }
    browsing.subscriptions.readNow();
  });

  // A note asked to be shown, as by the notice of an ended session, is shown in the column beside
  // the reader: from another space, the window goes to the reading space where it was left. On the
  // phone that column stands with an item open alone: a note the library does not keep yet is
  // shown in the notes tab as the note being made (notesspace.tsx), and another, with no item
  // open in the reading tab, at its address there.
  useNotebookAsked((noteId) => {
    if (phone && noteId !== undefined && unbornNote(noteId)) {
      if (shown !== "notes") {
        location.hash = links.notes;
      }
      return;
    }
    if (phone && noteId !== undefined && read.kind !== "item") {
      location.hash = addressLink({ page: "notes", place: { kind: "note", noteId } });
      return;
    }
    if (shown !== "read") {
      location.hash = links.read;
    }
  });

  return (
    <div className="app" data-space={shown} data-layer={phone ? atLayer[page] : undefined}>
      {!phone && (
        <Sidebar
          browsing={browsing}
          layout={layout}
          spaces={{
            shown,
            last,
            links,
            drawn,
            status,
            navs: {
              notes: <NotesNav state={notesState} folders={browsing.folders} entries={entries} />,
              subscriptions: (
                <SubscriptionsNav
                  state={subscriptionsState}
                  subscriptions={browsing.subscriptions}
                  folders={browsing.folders}
                  tally={browsing.tally}
                  order={browsing.order}
                />
              ),
            },
          }}
        />
      )}
      {drawn.has("read") && (
        <SpaceRegion
          space="read"
          shown={page}
          layers={layersOf("read", {
            link: addressLink({ page: "read", place: readList }),
            name: readListName(browsing.selection, browsing, say),
          })}
        >
          {phone && (
            <LayerInSight layer={1}>
              <PhoneHome page="read" adding={{ name: IMPORT_ONE, add: () => stepInto("import") }}>
                <ReadingHome browsing={browsing} onSelect={readFrom} />
              </PhoneHome>
            </LayerInSight>
          )}
          {phone && (
            <LayerInSight layer="add">
              <ImportLayer browsing={browsing} onImported={onImported} />
            </LayerInSight>
          )}
          <LayerInSight layer={2}>
            <ListColumn
              entries={entries.loaded}
              interrupted={entries.interrupted}
              refusal={entries.refusal}
              selected={selected}
              seen={seen}
              browsing={browsing}
              onChanged={entries.readNow}
            />
          </LayerInSight>
          <LayerInSight layer={3}>
            <ComparisonProvider>
              {reader}
              {side}
            </ComparisonProvider>
          </LayerInSight>
        </SpaceRegion>
      )}
      {drawn.has("notes") && (
        <SpaceRegion
          space="notes"
          shown={page}
          layers={layersOf("notes", {
            link: addressLink(notesListAddress(notesScope)),
            name: notesScopeName(notesScope, folderList, say),
          })}
        >
          <NotesSpace state={notesState} folders={browsing.folders} entries={entries} />
        </SpaceRegion>
      )}
      {drawn.has("subscriptions") && (
        <SpaceRegion
          space="subscriptions"
          shown={page}
          layers={layersOf("subscriptions", {
            link: addressLink(subscriptionsListAddress(subscriptionsScope)),
            name: subscriptionsScopeName(subscriptionsScope, folderList, say),
          })}
        >
          <SubscriptionsSpace
            state={subscriptionsState}
            subscriptions={browsing.subscriptions}
            folders={browsing.folders}
            tally={browsing.tally}
            placer={browsing.placer}
            order={browsing.order}
            seen={seen}
            left={browsing.left}
            onOpenItem={browsing.selectAt}
            onChanged={entries.readNow}
          />
        </SpaceRegion>
      )}
      {settingsDrawn && (
        <SpaceRegion
          space="settings"
          shown={page}
          layers={layersOf("settings", { link: SETTINGS_LINK, name: say(SETTINGS_PAGE) })}
        >
          <PaneBoundary key={SETTINGS_LINK}>
            {phone && (
              <LayerInSight layer={1}>
                <PhoneHome page="settings">
                  <SettingsHome />
                </PhoneHome>
              </LayerInSight>
            )}
            <LayerInSight layer={2}>
              <SettingsPage group={settingsGroup} alone={phone} />
            </LayerInSight>
          </PaneBoundary>
        </SpaceRegion>
      )}
      {phone && !(page === "read" && atLayer.read === 3 && selected !== undefined) && (
        <TabBar
          shown={page}
          links={{ ...links, settings: keptSettings }}
          status={status}
        />
      )}
      <AddPanel browsing={browsing} onImported={onImported} onChanged={entries.readNow} />
    </div>
  );
}

// The app's panes, by the address the window is at: the spaces, the reading space's reader with the
// item it has open, and the settings page. What the reader and the column beside it show is decided
// here, where the item is followed as the reader shows it.
function Shell() {
  const say = useWords();
  const address = useAddress();
  const kept = useKeptPlaces();
  const shown = spaceShown(address);
  const place = readingPlace(address, kept);
  const opened = place.kind === "item" ? place : undefined;
  const selected = opened?.itemId;
  const [imports, setImports] = useState(0);
  // The list is read again at once after an import, a reading started again in the reader, and
  // a press in the list column that changes what the library holds; and every minute while
  // nothing in it is under way, for what subscriptions brought meanwhile.
  const entries = useWatched(listItems, "items", (listed) => listed.some(isBeingRead), {
    interval: () => LIST_INTERVAL_MS,
    unanswered: isUnanswered,
  });
  const { seating, seated, unshown, pointer } = useSeating();
  // An item is seen as its reader is on show, and not while another space is.
  const seen = useSeeing(
    shown === "read" && seated?.itemId === selected ? seated : undefined,
    entries,
  );

  // The column shows the passage a citation opens the item for, once the item's reader is on
  // show.
  function openItem(itemId: string) {
    location.hash = itemLink(itemId);
  }

  // An item the add panel read in opens in the reading space, as a jump from whichever space the
  // panel was opened in: by a step of history of its own, where the window is not at it already.
  function openImported(entry: ItemEntry) {
    setImports((before) => before + 1);
    entries.readNow();
    const link = itemLink(entry.id);
    if (location.hash !== link) {
      location.hash = link;
    }
  }

  const reader =
    selected === undefined ? (
      <Notice failed={false}>{say(NOTHING_OPEN)}</Notice>
    ) : (
      // An import may have started the open item's reading again, so the pane is rebuilt
      // after every import and reads the item again.
      <PaneBoundary key={`${selected}:${imports}`}>
        <ItemPane itemId={selected} revision={opened?.revision} onReading={entries.readNow} />
      </PaneBoundary>
    );
  const side = (
    <SideColumn
      selected={selected}
      seated={seated}
      unshown={unshown}
      pointer={pointer}
      reading={shown === "read"}
      onOpen={openItem}
    />
  );

  return (
    <SeatingProvider value={seating}>
      <Spaces
        address={address}
        kept={kept}
        entries={entries}
        seen={seen}
        selected={selected}
        reader={reader}
        side={side}
        onImported={openImported}
      />
      <UndoLine />
    </SeatingProvider>
  );
}

// The library of whom the app is for: the panes, or for an account not yet welcomed, the welcome
// in their place. Its preferences are kept from the first.
// What this tab kept: the note open, the note an excerpt was put into last, and where each space
// was last.
function readKeptForTab(): true {
  openKeptNote();
  readKeptLastNoted();
  readKeptPlaces();
  return true;
}

// The library, of the one person or of the account signed in; where its session ended while a
// note held text not kept, the same library, kept as it was, under what the page says of it.
function Library({
  account,
  unkeptNote,
}: {
  account: Account | undefined;
  unkeptNote: string | undefined;
}) {
  // Read as the library is first drawn, before anything in it reads them, and in the same pass:
  // a pass of its own would let the question of whom the page is for go before the panes'
  // requests (account.ts, useVisitorAsked).
  useState(readKeptForTab);
  usePreferencesKept();
  return (
    <>
      {unkeptNote !== undefined && (
        <EndedNotice forAccount={account !== undefined} noteId={unkeptNote} />
      )}
      {account !== undefined && !account.welcomed ? (
        <WelcomePage name={account.name} />
      ) : (
        <SideFoldProvider>
          <Shell />
        </SideFoldProvider>
      )}
    </>
  );
}

// The app, as whom it is for: nothing until the service says, and why where it does not; the
// entrance while nobody is signed in, with accounts on; and otherwise the library, of the one
// person it serves with accounts off, or of the account signed in, which stays drawn where its
// session ends while a note holds text not kept.
export function App() {
  const visitor = useVisitor();
  useVisitorAsked();
  switch (visitor.kind) {
    case "asking":
      return null;
    case "unanswered":
      return <ServiceUnanswered error={visitor.error} />;
    case "signed_out":
      return <SignInPage ended={visitor.ended} />;
    case "single_user":
      return <Library account={undefined} unkeptNote={undefined} />;
    case "signed_in":
      return <Library account={visitor.account} unkeptNote={undefined} />;
    case "ended":
      return <Library account={visitor.account} unkeptNote={visitor.note} />;
  }
}
