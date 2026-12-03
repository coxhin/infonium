import { Component, useEffect, useRef, useState, type ReactNode } from "react";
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
  type ItemDocument,
  type ItemEntry,
  type ItemRevisions,
  type Revision,
} from "./client";
import { ArrivedPages } from "./arrival";
import { EndedNotice } from "./endednotice";
import { OPENING } from "./commonwords";
import { fetchFormulaSetting, formulasReadyFor } from "./formula";
import { fetchRenderer } from "./pages";
import { ListColumn } from "./listcolumn";
import { itemLink, linkedItem, linkOf, SETTINGS_LINK, useLink } from "./links";
import { LIST_INTERVAL_MS, reasonOf, useWatched, type Loaded, type Watched } from "./loading";
import { openKeptNote } from "./notelist";
import { readKeptLastNoted } from "./notes";
import { isBeingRead } from "./entry";
import { useRevisions } from "./itemrevisions";
import { useBrowsing } from "./browsing";
import { usePreferencesKept } from "./preferences";
import { ReaderPane } from "./readerpane";
import { ReadItem, type ReadEntry } from "./reading";
import { EarlierLine, NOT_REREADING, type Rereading, type Revising } from "./revisions";
import type { Seat } from "./seat";
import { SettingsPage } from "./settingspage";
import { SeatingProvider, SideColumn, useCannotShow, useSeating } from "./side";
import { SideFoldProvider } from "./sidefold";
import { Sidebar } from "./sidebar";
import { useSidebarLayout } from "./sidebarlayout";
import { ServiceUnanswered } from "./serviceunanswered";
import { SignInPage } from "./signinpage";
import { PDF_MEDIA_TYPE } from "./views";
import { WelcomePage } from "./welcomepage";
import { useWords, type Say, type Words } from "./words";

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
  zh: "粘贴一个网址或上传一个文件，或从左侧打开一篇。",
  en: "Paste an address or upload a file, or open an item on the left.",
};

// What the reader says where it has no item to show.
function Notice({ failed, children }: { failed: boolean; children: ReactNode }) {
  return (
    <ReaderPane>
      <p className={failed ? "status failed" : "status"}>{children}</p>
    </ReaderPane>
  );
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
    if (wanted === undefined || (underway && onShow)) {
      return undefined;
    }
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
      (itemDocument) => current && setOpened({ shown: wanted, itemDocument, holding }),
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
    };
  }, [key, underway]);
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
    if (linkedItem(location.hash)?.revision !== undefined) {
      location.hash = itemLink(entry.id);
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
  } = useWatched(() => readEntry(itemId), itemId, isBeingRead);
  useCannotShow(itemId, unshownReason(entry, say));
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
  switch (reading.attempt.kind) {
    case "underway":
      // A PDF read for the first time is shown as it arrived while it is read.
      return reading.attempt.arrival?.media_type === PDF_MEDIA_TYPE ? (
        <ArrivedPages itemId={itemId} />
      ) : (
        <Notice failed={false}>{say(READING)}</Notice>
      );
    case "failed":
      return (
        <Notice failed>
          {say(UNREAD)}
          {reading.attempt.reason}
        </Notice>
      );
  }
}

// Tells the service, once for each item, when a read item's document is first on show in the
// reader, which seats only a document; an item the list says was seen already is not told again.
// What the service answers is put in the list at once, and the items told are handed to the list
// column, for what it shows as new to change with it.
function useSeeing(seated: Seat | undefined, entries: Watched<ItemEntry[]>): ReadonlySet<string> {
  const [seen, setSeen] = useState<ReadonlySet<string>>(new Set());
  const told = useRef(new Set<string>());
  const { loaded, answer } = entries;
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
        setSeen((before) => new Set(before).add(itemId));
      },
      // Not told this time; the next time the item is on show, it is told again.
      () => told.current.delete(itemId),
    );
  }, [seated?.itemId, seated?.life]);
  return seen;
}

// The sidebar and the list column, which share the state of browsing: what the sidebar has
// selected, and what it is drawn from. It is kept here, apart from the reader's, so that a press
// in either draws these two columns alone.
function BrowsingColumns({
  entries,
  seen,
  selected,
  onImported,
}: {
  entries: Watched<ItemEntry[]>;
  seen: ReadonlySet<string>;
  selected: string | undefined;
  onImported: (entry: ItemEntry) => void;
}) {
  const [openedAtStart] = useState(selected);
  const browsing = useBrowsing(entries, seen, openedAtStart);
  const layout = useSidebarLayout();
  return (
    <>
      <Sidebar browsing={browsing} layout={layout} />
      <ListColumn
        entries={entries.loaded}
        interrupted={entries.interrupted}
        refusal={entries.refusal}
        selected={selected}
        seen={seen}
        browsing={browsing}
        layout={layout}
        onImported={onImported}
        onChanged={entries.readNow}
      />
    </>
  );
}

// The four panes. In the reader's place stands the item the link opens, or the settings page.
function Panes() {
  const say = useWords();
  const link = useLink();
  const linked = linkedItem(link);
  const selected = linked?.itemId;
  const [imports, setImports] = useState(0);
  // The list is read again at once after an import, a reading started again in the reader, and
  // a press in the list column that changes what the library holds; and every minute while
  // nothing in it is under way, for what subscriptions brought meanwhile.
  const entries = useWatched(listItems, "items", (listed) => listed.some(isBeingRead), {
    interval: () => LIST_INTERVAL_MS,
    unanswered: isUnanswered,
  });
  const { seating, seated, unshown, pointer } = useSeating();
  const seen = useSeeing(seated?.itemId === selected ? seated : undefined, entries);

  // The column shows the passage a citation opens the item for, once the item's reader is on
  // show.
  function openItem(itemId: string) {
    location.hash = itemLink(itemId);
  }

  function openImported(entry: ItemEntry) {
    setImports(imports + 1);
    entries.readNow();
    location.hash = itemLink(entry.id);
  }

  return (
    <SeatingProvider value={seating}>
      <div className="app">
        <BrowsingColumns
          entries={entries}
          seen={seen}
          selected={selected}
          onImported={openImported}
        />
        {link === SETTINGS_LINK ? (
          <PaneBoundary key={SETTINGS_LINK}>
            <SettingsPage />
          </PaneBoundary>
        ) : selected === undefined ? (
          <Notice failed={false}>{say(NOTHING_OPEN)}</Notice>
        ) : (
          // An import may have started the open item's reading again, so the pane is rebuilt
          // after every import and reads the item again.
          <PaneBoundary key={`${selected}:${imports}`}>
            <ItemPane itemId={selected} revision={linked?.revision} onReading={entries.readNow} />
          </PaneBoundary>
        )}
        <SideColumn
          selected={selected}
          seated={seated}
          unshown={unshown}
          pointer={pointer}
          onOpen={openItem}
        />
      </div>
    </SeatingProvider>
  );
}

// The library of whom the app is for: the panes, or for an account not yet welcomed, the welcome
// in their place. Its preferences are kept from the first.
// What this tab kept of its notes: the one open, and the one an excerpt was put into last.
function readKeptNotes(): true {
  openKeptNote();
  readKeptLastNoted();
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
  useState(readKeptNotes);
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
          <Panes />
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
      return <ServiceUnanswered reason={visitor.reason} />;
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
