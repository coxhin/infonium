import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import type { Browsing } from "./browsing";
import {
  importLink,
  importUpload,
  isUnanswered,
  lookAt,
  lookForFollowing,
  readEntry,
  Refused,
  requestReason,
  subscribe,
  type FollowableLook,
  type Folder,
  type ItemEntry,
  type LatestEntry,
  type Look,
  type PageRule,
  type Subscription,
  type Way,
} from "./client";
import { CANCEL, RETRY } from "./commonwords";
import { isBeingRead } from "./entry";
import { FolderGone } from "./folders";
import { Interruption } from "./interruption";
import { addressLink, itemLink, readScopeAddress, webAddress } from "./links";
import { useWatched } from "./loading";
import { ArticlePreview, FilePreview, FollowablePreview, SiteFollowing } from "./lookcards";
import { tabbedInDialog } from "./menu";
import { PageFeed, pageReason } from "./pagefeed";
import { fetchRenderer } from "./pages";
import { Sign } from "./signs";
import { landAfterAdding } from "./spacelanding";
import { FOLLOWS, WAYS, WAY_NAMES } from "./subscriptioncontrols";
import { ADMITTED_AT_FIRST } from "./subscriptions";
import { PDF_MEDIA_TYPE } from "./views";
import { useWords, type Words } from "./words";
import "./addpanel.css";

// The one way of adding to the library (docs/reference.md, "The add panel and the look"): a
// dialog in the window's middle with one field, which takes an address pasted or typed, or a file
// dropped on the panel or chosen. An address is looked at before anything is kept, and the panel
// shows what the look tells, with the presses that read it or subscribe to it; a file is read at
// once. What is added lands the window in the reading space, at the item read or the subscription
// made, by a step of history of its own.

const TITLE: Words = { zh: "添加", en: "Add" };
const CLOSE: Words = { zh: "关闭", en: "Close" };
const ADDRESS: Words = { zh: "网址", en: "Address" };
const PASTE: Words = { zh: "贴一个网址，或把文件拖进来", en: "Paste an address, or drop a file here" };
const DROP_HERE: Words = {
  zh: "把 PDF、录音或视频文件拖到这里",
  en: "Drop a PDF, a recording or a video here",
};
const LET_GO: Words = { zh: "松开就读这个文件", en: "Let go to read the file" };
const CHOOSE_FILE: Words = { zh: "选择文件…", en: "Choose a file…" };
const TAKES: Words = {
  zh: "能加：网页文章、PDF、录音和视频；能订阅的网站、播客和视频频道。",
  en: "You can add web articles, PDFs, recordings and videos, and subscribe to sites, podcasts and video channels.",
};
const ONE_FILE: Words = { zh: "一次只能读一个文件。", en: "One file at a time." };
const NOT_WHILE_ADDING: Words = {
  zh: "正在添加，等它完成再拖新的文件或网址进来。",
  en: "Something is being added; drop a file or an address once it is done.",
};
const LOOKING: Words = { zh: "正在看这是什么…", en: "Looking at what this is…" };
const UNLOOKED: Words<(reason: string) => string> = {
  zh: (reason) => `没能看这个网址：${reason}`,
  en: (reason) => `The address could not be looked at: ${reason}`,
};
const UNTOLD: Words<(reason: string) => string> = {
  zh: (reason) => `看不出这是什么：${reason}`,
  en: (reason) => `What this is cannot be told: ${reason}`,
};
const READ_ANYWAY_HINT: Words = {
  zh: "还可以照旧读这一篇：读的时候会再试一次，读不出来会说原因。",
  en: "You can still read it: reading tries again, and says why where it cannot.",
};
const READ_THIS: Words = { zh: "读这一篇", en: "Read this" };
const READ_ANYWAY: Words = { zh: "仍然读这一篇", en: "Read it anyway" };
const READ_ENTRY: Words = { zh: "读取", en: "Read" };
const SUBSCRIBE: Words = { zh: "订阅", en: "Subscribe" };
// A press while what it asked for is under way.
const READING_PRESSED: Words = { zh: "读取中…", en: "Reading…" };
const SUBSCRIBING_PRESSED: Words = { zh: "订阅中…", en: "Subscribing…" };
const SEEKING: Words = { zh: "正在找这个网站的订阅源…", en: "Looking for the site's feed…" };
const FOLDER: Words = { zh: "分类", en: "Folder" };
const UNFILED: Words = { zh: "未分类", en: "Unfiled" };
const SENDING_FILE: Words = { zh: "正在上传…", en: "Uploading…" };
const READING: Words = { zh: "正在读取…", en: "Reading…" };
const READING_LONG: Words = {
  zh: "PDF 和录音可能需要几分钟；关掉这个框也会接着读。",
  en: "A PDF or a recording may take a few minutes; closing this keeps it reading.",
};
const OPEN_NOW: Words = { zh: "先打开", en: "Open now" };
const SUBSCRIBING: Words = {
  zh: "正在查找并读取订阅源，可能要半分钟…",
  en: "Finding and reading the feed. This may take half a minute…",
};
const UNREAD: Words<(reason: string) => string> = {
  zh: (reason) => `读取失败：${reason}`,
  en: (reason) => `Reading failed: ${reason}`,
};
const UNSUBSCRIBED: Words<(reason: string) => string> = {
  zh: (reason) => `没有订阅：${reason}`,
  en: (reason) => `Not subscribed: ${reason}`,
};
const READ_IN: Words = { zh: "已读进文库", en: "In the library" };
const SUBSCRIBED: Words = { zh: "已订阅", en: "Subscribed" };
const OPEN: Words = { zh: "打开", en: "Open" };

// Kinds of file the file dialog offers; what a file really is, the service tells from its bytes.
const UPLOADABLE = "application/pdf,audio/*,video/*,text/html,.html,.htm";
// How long the field waits after the last key before it looks at what was typed; an address
// pasted, or entered by Enter, is looked at at once.
const LOOK_AFTER_TYPING_MS = 700;
// How many of a feed's newest postings a subscription that only lists its new items reads at once.
const NONE_ADMITTED = 0;
// What the service answers a subscription into a folder that is no longer there.
const NOT_FOUND = 404;
// What a drag carries: files, or an address dragged from a page or another tab.
const FILES = "Files";
const ADDRESS_LIST = "text/uri-list";
const PLAIN_TEXT = "text/plain";

// What the panel can add of what it was given, each by a key of its own: the page looked at (an
// article, a PDF, a recording, or one that tells nothing, read anyway), the feed the look found,
// one of the feed's latest entries, and a file.
const PAGE = "page";
const FOLLOW = "follow";
const FILE = "file";

function entryOffer(entry: LatestEntry): string {
  return `entry ${entry.address}`;
}

// What the field's address has come to: nothing entered, a look under way, its answer, or why the
// look could not be asked.
type Looked =
  | { state: "none" }
  | { state: "looking"; address: string }
  | { state: "looked"; address: string; look: Look }
  | { state: "unlooked"; address: string; reason: string };

// The feed of the page looked at, as an article's site keeps one, or a page that could not be
// fetched may: not asked, being looked for, found, or none.
type Seeking =
  | { state: "none" }
  | { state: "seeking" }
  | { state: "found"; followable: FollowableLook }
  | { state: "absent" };

// What is under way of adding, by the offer it adds: the request that adds it, the reading of the
// item it made, or why it failed.
type Adding =
  | { state: "idle" }
  | { state: "asking"; offer: string }
  | { state: "reading"; offer: string; entry: ItemEntry }
  | { state: "failed"; offer: string; reason: string };

// What an offer taken came to: an item in the library, or a subscription.
type Taken = { kind: "item"; itemId: string } | { kind: "subscription"; subscriptionId: string };

// A file given: its name, and whether it is of a kind that takes minutes to read.
type GivenFile = { name: string; long: boolean };

const NOTHING_LOOKED: Looked = { state: "none" };
const NOT_SEEKING: Seeking = { state: "none" };
const ABSENT: Seeking = { state: "absent" };
const IDLE: Adding = { state: "idle" };
const NOTHING_TAKEN: ReadonlyMap<string, Taken> = new Map();
const DEFAULT_WAY: Way = "reads";

// The panel is asked open from anywhere: the sidebar's press, the rail's, and a phone's tab. Each
// asking names the control that asked, which the keyboard goes back to as the panel closes.
type Asking = { count: number; opener: HTMLElement | null };
let asking: Asking = { count: 0, opener: null };
const askers = new Set<() => void>();

// Opens the add panel, the keyboard in its field; the keyboard goes back to the opener given as
// the panel closes, where the opener is still there to take it.
export function openAddPanel(opener: HTMLElement | null = null): void {
  asking = { count: asking.count + 1, opener };
  askers.forEach((told) => told());
}

function onAsked(told: () => void): () => void {
  askers.add(told);
  return () => askers.delete(told);
}

function useAsking(): Asking {
  return useSyncExternalStore(onAsked, () => asking);
}

function carries(event: DragEvent, kind: string): boolean {
  return event.dataTransfer.types.includes(kind);
}

// The address a drag dropped, as a page's link or a tab gives it, or as words.
function droppedAddress(event: DragEvent): string {
  const listed = event.dataTransfer
    .getData(ADDRESS_LIST)
    .split(/\r?\n/)
    .find((line) => line.trim() !== "" && !line.startsWith("#"));
  return (listed ?? event.dataTransfer.getData(PLAIN_TEXT)).trim();
}

function isLongFile(file: File): boolean {
  return (
    file.type === PDF_MEDIA_TYPE || file.type.startsWith("audio/") || file.type.startsWith("video/")
  );
}

function subscriptionAddress(subscriptionId: string): string {
  return addressLink(readScopeAddress({ kind: "subscription", subscriptionId }));
}

// What of a look can still be added: the page, the feed found for it, the feed looked at and each
// of its latest entries; a feed subscribed to already is no longer offered. An address that could
// not be looked at is still offered to read, where it is a web address.
function offersOf(looked: Looked, seeking: Seeking, pageOffer?: PageRule): string[] {
  const found =
    pageOffer || (seeking.state === "found" && seeking.followable.subscribed === null)
      ? [FOLLOW]
      : [];
  if (looked.state === "unlooked") {
    return webAddress(looked.address) === null ? found : [PAGE, ...found];
  }
  if (looked.state !== "looked") {
    return found;
  }
  const { look } = looked;
  switch (look.kind) {
    case "article":
    case "pdf":
    case "recording":
      return [PAGE, ...found];
    case "untold":
      return look.address === null ? found : [PAGE, ...found];
    case "followable":
      return [...(look.subscribed === null ? [FOLLOW] : []), ...look.entries.map(entryOffer)];
  }
}

// Watches the item being read until its reading settles, and hands it on then; says why while the
// service does not answer, or refused to say how the reading stands.
function ReadingWatch({
  itemId,
  onSettled,
}: {
  itemId: string;
  onSettled: (entry: ItemEntry) => void;
}) {
  const { loaded, interrupted, refusal } = useWatched(
    () => readEntry(itemId),
    itemId,
    isBeingRead,
    { unanswered: isUnanswered },
  );
  const settled = useRef(onSettled);
  settled.current = onSettled;
  useEffect(() => {
    if (loaded.state === "ready" && !isBeingRead(loaded.value)) {
      settled.current(loaded.value);
    }
  }, [loaded]);
  if (loaded.state === "failed") {
    return <p className="status failed">{loaded.reason}</p>;
  }
  return interrupted ? <Interruption refusal={refusal} /> : null;
}

// A line that says what is under way, with the sign that it is.
function Waiting({ children }: { children: ReactNode }) {
  return <p className="add-waiting">{children}</p>;
}

// What an offer taken came to, with the press that opens it.
function TakenMark({ taken, onOpen }: { taken: Taken; onOpen: () => void }) {
  const say = useWords();
  return (
    <span className="add-done">
      <span className="add-done-said">
        <span aria-hidden="true">✓ </span>
        {say(taken.kind === "item" ? READ_IN : SUBSCRIBED)}
      </span>
      <button type="button" className="quiet" onClick={onOpen}>
        {say(OPEN)}
      </button>
    </span>
  );
}

// The folder a new subscription goes into and the way it follows its feed.
function FollowChoices({
  folders,
  folder,
  way,
  busy,
  onFolder,
  onWay,
}: {
  folders: Browsing["placer"]["folders"];
  folder: Folder | null;
  way: Way;
  busy: boolean;
  onFolder: (folder: Folder | null) => void;
  onWay: (way: Way) => void;
}) {
  const say = useWords();
  const folderId = useId();
  const wayId = useId();
  return (
    <div className="add-choices">
      <span className="add-choice">
        <label className="add-choice-name" htmlFor={folderId}>
          {say(FOLDER)}
        </label>
        <select
          id={folderId}
          value={folder?.id ?? ""}
          disabled={busy}
          onChange={(event) =>
            onFolder(folders.find((each) => each.id === event.target.value) ?? null)
          }
        >
          <option value="">{say(UNFILED)}</option>
          {folder !== null && !folders.some((each) => each.id === folder.id) && (
            <option value={folder.id} disabled>
              {folder.name}
            </option>
          )}
          {folders.map((each) => (
            <option key={each.id} value={each.id}>
              {each.name}
            </option>
          ))}
        </select>
      </span>
      <span className="add-choice">
        <span className="add-choice-name" id={wayId}>
          {say(FOLLOWS)}
        </span>
        <span className="seg" role="group" aria-labelledby={wayId}>
          {WAYS.map((each) => (
            <button
              key={each}
              type="button"
              aria-pressed={each === way}
              aria-disabled={busy}
              onClick={() => !busy && onWay(each)}
            >
              {say(WAY_NAMES[each])}
            </button>
          ))}
        </span>
      </span>
    </div>
  );
}

// The add panel, drawn once over every space; openAddPanel opens it. While it is open nothing of
// the space under it changes until something is added; Back or Forward close it, as they close
// menus and questions. Closed, a look under way is given up and what the panel held is cleared;
// but closed as it lands, the panel keeps what it showed while that offers more to add, as an
// article's site to subscribe to, so that opening it again offers it, and the keyboard lands where
// a jump to the reading space lands it.
export function AddPanel({
  browsing,
  onImported,
  onChanged,
}: {
  browsing: Browsing;
  // An item read: the window lands on it in the reading space.
  onImported: (entry: ItemEntry) => void;
  // The library holds an item it did not, though the panel left it before it was read.
  onChanged: () => void;
}) {
  const say = useWords();
  const asked = useAsking();
  const titleId = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const fileField = useRef<HTMLInputElement>(null);
  // The control the keyboard goes back to as the panel closes, unless it closes as it lands, on
  // the item read or the subscription made.
  const opener = useRef<HTMLElement | null>(null);
  const landedOn = useRef<Taken["kind"] | undefined>(undefined);
  // Whether the panel is open, as close() leaves it at once, before the panel is drawn closed.
  const shown = useRef(false);
  const handled = useRef(asked.count);
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [looked, setLooked] = useState<Looked>(NOTHING_LOOKED);
  const [seeking, setSeeking] = useState<Seeking>(NOT_SEEKING);
  const [pageOffer, setPageOffer] = useState<PageRule>();
  const [file, setFile] = useState<GivenFile>();
  const [adding, setAdding] = useState<Adding>(IDLE);
  const [taken, setTaken] = useState(NOTHING_TAKEN);
  const [folder, setFolder] = useState<Folder | null>(null);
  const [way, setWay] = useState<Way>(DEFAULT_WAY);
  const [dropping, setDropping] = useState(false);
  // What the panel says of a drop it did not take: several files, or anything while it adds.
  const [refusedDrop, setRefusedDrop] = useState<Words>();
  // The round of what the panel was given: an answer that arrives for an earlier one is dropped,
  // and an earlier look is given up.
  const round = useRef(0);
  const looking = useRef<AbortController>(undefined);
  const typing = useRef<ReturnType<typeof setTimeout>>(undefined);
  const pasted = useRef(false);
  const latest = useRef({ browsing, onImported, onChanged, pageOffer });
  latest.current = { browsing, onImported, onChanged, pageOffer };
  const busy = adding.state === "asking" || adding.state === "reading";

  useEffect(() => {
    if (asked.count !== handled.current) {
      handled.current = asked.count;
      opener.current = asked.opener;
      landedOn.current = undefined;
      shown.current = true;
      setOpen(true);
    }
  }, [asked]);

  useLayoutEffect(() => {
    const element = dialog.current;
    if (element === null) {
      return;
    }
    if (open && !element.open) {
      element.showModal();
      field.current?.focus();
      field.current?.select();
    } else if (!open && element.open) {
      element.close();
      const back = opener.current;
      opener.current = null;
      const landed = landedOn.current;
      landedOn.current = undefined;
      if (landed !== undefined) {
        landAfterAdding(landed === "item");
      } else if (back?.isConnected === true && back.closest("[inert]") === null) {
        back.focus({ preventScroll: true });
      }
    }
  }, [open]);

  useEffect(() => () => clearTimeout(typing.current), []);

  // Back or Forward while the panel is open close it. An address the panel lands the window at is
  // set once the panel is closed, which shown already says.
  useEffect(() => {
    if (!open) {
      return undefined;
    }
    const left = () => {
      if (shown.current) {
        close(false);
      }
    };
    addEventListener("hashchange", left);
    // close() reads only refs and state setters, which stay the same from one drawing to the next.
    return () => removeEventListener("hashchange", left);
  }, [open]);

  // Gives up what the panel was given: the look under way is ended, and what came of it goes.
  function giveUp() {
    clearTimeout(typing.current);
    looking.current?.abort();
    looking.current = undefined;
    round.current += 1;
    setSeeking(NOT_SEEKING);
    setPageOffer(undefined);
    setFile(undefined);
    setAdding(IDLE);
    setTaken(NOTHING_TAKEN);
    setFolder(null);
    setWay(DEFAULT_WAY);
    setRefusedDrop(undefined);
  }

  // Closes the panel; kept, it holds what it showed for when it opens again.
  function close(kept: boolean) {
    shown.current = false;
    if (!kept) {
      giveUp();
      setText("");
      setLooked(NOTHING_LOOKED);
    }
    setDropping(false);
    setOpen(false);
  }

  // Closed as something was added, the panel keeps what it showed while that offers more, and the
  // keyboard lands on what was added once the window is at it.
  function closeLanded(nowTaken: ReadonlyMap<string, Taken>, landed: Taken["kind"]) {
    landedOn.current = landed;
    const offers = offersOf(looked, seeking, latest.current.pageOffer);
    close(offers.some((offer) => !nowTaken.has(offer)));
  }

  function seek(page: string, mine: number, signal: AbortSignal) {
    setSeeking({ state: "seeking" });
    lookForFollowing(page, signal).then(
      (found) => {
        if (mine === round.current) {
          setSeeking(found.kind === "followable" ? { state: "found", followable: found } : ABSENT);
        }
      },
      () => mine === round.current && setSeeking(ABSENT),
    );
  }

  // Looks at the address entered, giving up the look before; the same address looked at already,
  // or being looked at, is only asked again if the reader retries an untold result.
  function lookAtText(entered: string, retry = false) {
    clearTimeout(typing.current);
    const address = entered.trim();
    if (
      (looked.state === "looking" ||
        (looked.state === "looked" && !(retry && looked.look.kind === "untold"))) &&
      looked.address === address
    ) {
      return;
    }
    giveUp();
    if (address === "") {
      setLooked(NOTHING_LOOKED);
      return;
    }
    const mine = round.current;
    const controller = new AbortController();
    looking.current = controller;
    setLooked({ state: "looking", address });
    lookAt(address, controller.signal).then(
      (look) => {
        if (mine !== round.current) {
          return;
        }
        setLooked({ state: "looked", address, look });
        if (look.kind === "followable") {
          setWay(look.way);
          setFolder(
            latest.current.browsing.placer.folders.find((each) => each.id === look.folder) ?? null,
          );
        }
        // An article's site may keep a feed, and a recording of a media page may belong to a list,
        // a show or a channel that can be followed; so may the site of a page not fetched.
        const page =
          look.kind === "article" ||
          ((look.kind === "recording" || look.kind === "untold") && look.site_unknown)
            ? look.address
            : null;
        if (page !== null) {
          seek(page, mine, controller.signal);
        }
      },
      (error: unknown) => {
        if (mine === round.current) {
          setLooked({ state: "unlooked", address, reason: requestReason(error) });
        }
      },
    );
  }

  function changed(event: ChangeEvent<HTMLInputElement>) {
    const entered = event.target.value;
    setText(entered);
    clearTimeout(typing.current);
    if (pasted.current || entered.trim() === "") {
      pasted.current = false;
      lookAtText(entered);
      return;
    }
    typing.current = setTimeout(() => lookAtText(entered), LOOK_AFTER_TYPING_MS);
  }

  function submitted(event: FormEvent) {
    event.preventDefault();
    if (!busy) {
      lookAtText(text, true);
    }
  }

  // Reads in what an offer asks for, by the request given; the window lands on the item once it
  // is read, and a reading that fails says why in the panel and lands nowhere.
  function read(offer: string, importing: () => Promise<ItemEntry>) {
    const mine = round.current;
    setAdding({ state: "asking", offer });
    setRefusedDrop(undefined);
    importing().then(
      (entry) => {
        latest.current.onChanged();
        if (mine !== round.current) {
          return;
        }
        if (isBeingRead(entry)) {
          setAdding({ state: "reading", offer, entry });
        } else {
          settled(offer, entry);
        }
      },
      (error: unknown) => {
        if (mine === round.current) {
          setAdding({ state: "failed", offer, reason: requestReason(error) });
        }
      },
    );
  }

  function settled(offer: string, entry: ItemEntry) {
    const { reading } = entry;
    if (reading.kind === "unread" && reading.attempt.kind === "failed") {
      setAdding({ state: "failed", offer, reason: reading.attempt.reason });
      return;
    }
    landOn(offer, entry);
  }

  function landOn(offer: string, entry: ItemEntry) {
    const nowTaken = new Map(taken).set(offer, { kind: "item", itemId: entry.id } as const);
    setTaken(nowTaken);
    setAdding(IDLE);
    closeLanded(nowTaken, "item");
    latest.current.onImported(entry);
  }

  function readFile(chosen: File) {
    giveUp();
    setText("");
    setLooked(NOTHING_LOOKED);
    setFile({ name: chosen.name, long: isLongFile(chosen) });
    // A PDF is shown while it is read, by pdf.js, which is fetched as the file is sent rather
    // than after it. A failure is told by the pages.
    if (chosen.type === PDF_MEDIA_TYPE) {
      fetchRenderer().catch(() => undefined);
    }
    read(FILE, () => importUpload(chosen));
  }

  function chosenFile(event: ChangeEvent<HTMLInputElement>) {
    const chosen = event.target.files?.[0];
    // The same file can be chosen again only once the field has let go of it.
    event.target.value = "";
    if (chosen !== undefined) {
      readFile(chosen);
    }
  }

  // Subscribes to the feed found, in the folder and the way chosen as it was pressed, all in one
  // request, which the service carries out whatever the panel does meanwhile; the window lands on
  // the subscription unless the panel was left. A folder gone meanwhile is said by its name.
  async function follow(address: string, page?: PageRule) {
    const mine = round.current;
    const chosen = { folder, way };
    const folderName =
      browsing.placer.folders.find((each) => each.id === chosen.folder?.id)?.name ??
      chosen.folder?.name ??
      "";
    setAdding({ state: "asking", offer: FOLLOW });
    setRefusedDrop(undefined);
    let made: Subscription;
    try {
      made = await subscribe(
        address,
        chosen.way === DEFAULT_WAY ? ADMITTED_AT_FIRST : NONE_ADMITTED,
        chosen.way,
        chosen.folder?.id ?? null,
        page,
      );
    } catch (error) {
      if (mine === round.current) {
        const reason =
          chosen.folder !== null && error instanceof Refused && error.status === NOT_FOUND
            ? new FolderGone(folderName).message
            : requestReason(error);
        setAdding({ state: "failed", offer: FOLLOW, reason: page ? pageReason(reason, say) : reason });
      }
      return;
    }
    if (mine !== round.current) {
      // The panel was left meanwhile: the subscription is listed, and nothing lands.
      latest.current.browsing.subscriptions.readNow();
      latest.current.onChanged();
      return;
    }
    await latest.current.browsing.subscribed(made, null);
    const nowTaken = new Map(taken).set(FOLLOW, {
      kind: "subscription",
      subscriptionId: made.id,
    } as const);
    setTaken(nowTaken);
    setAdding(IDLE);
    closeLanded(nowTaken, "subscription");
  }

  // Opens what was added, or a subscription made before, as a jump to the reading space.
  function openTaken(was: Taken) {
    closeLanded(taken, was.kind);
    location.hash =
      was.kind === "item" ? itemLink(was.itemId) : subscriptionAddress(was.subscriptionId);
  }

  // An item that is still read is opened now, as the reader shows it while it is read.
  function openNow() {
    if (adding.state === "reading") {
      landOn(adding.offer, adding.entry);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLDialogElement>) {
    // The panel holds the keyboard: no key in it reaches what is under it.
    event.stopPropagation();
    if (event.nativeEvent.isComposing) {
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      close(false);
    } else if (event.key === "Tab" && dialog.current !== null) {
      event.preventDefault();
      tabbedInDialog(event, dialog.current);
    }
  }

  // A drag the panel would take is let in. While the panel adds, it is refused there, saying why,
  // so that the browser does not open a file dropped on the panel in place of the app.
  function draggedOver(event: DragEvent<HTMLDialogElement>) {
    const files = carries(event, FILES);
    if (!(files || carries(event, ADDRESS_LIST) || carries(event, PLAIN_TEXT))) {
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = busy ? "none" : "copy";
    setDropping(files && !busy);
    if (busy) {
      setRefusedDrop(NOT_WHILE_ADDING);
    }
  }

  function dragLeft(event: DragEvent<HTMLDialogElement>) {
    const next = event.relatedTarget;
    if (!(next instanceof Node && event.currentTarget.contains(next))) {
      setDropping(false);
    }
  }

  // A file dropped is read at once; several are refused, and so is anything while the panel adds;
  // an address dropped is looked at.
  function dropped(event: DragEvent<HTMLDialogElement>) {
    event.preventDefault();
    setDropping(false);
    if (busy) {
      setRefusedDrop(NOT_WHILE_ADDING);
      return;
    }
    const files = [...event.dataTransfer.files];
    if (files.length > 1) {
      setRefusedDrop(ONE_FILE);
      return;
    }
    const [one] = files;
    if (one !== undefined) {
      readFile(one);
      return;
    }
    const address = droppedAddress(event);
    if (address !== "") {
      setText(address);
      lookAtText(address);
    }
  }

  // The press of an offer: what it adds; while that is under way, saying so; once added, what
  // came of it, with the press that opens that.
  function offerPress(offer: string, label: Words, act: () => void, primary = false): ReactNode {
    const was = taken.get(offer);
    if (was !== undefined) {
      return <TakenMark taken={was} onOpen={() => openTaken(was)} />;
    }
    const under = (adding.state === "asking" || adding.state === "reading") && adding.offer === offer;
    return (
      <button
        type="button"
        className={primary ? "primary" : undefined}
        aria-disabled={busy}
        onClick={() => !busy && act()}
      >
        {under ? say(offer === FOLLOW ? SUBSCRIBING_PRESSED : READING_PRESSED) : say(label)}
      </button>
    );
  }

  // A feed subscribed to already is opened rather than offered.
  function followPress(followable: FollowableLook, primary: boolean): ReactNode {
    const held = followable.subscribed;
    if (held === null || taken.has(FOLLOW)) {
      return offerPress(FOLLOW, SUBSCRIBE, () => void follow(followable.address), primary);
    }
    const was: Taken = { kind: "subscription", subscriptionId: held };
    return <TakenMark taken={was} onOpen={() => openTaken(was)} />;
  }

  function pagePress(address: string, label: Words): ReactNode {
    return offerPress(PAGE, label, () => read(PAGE, () => importLink(address)), true);
  }

  // Whether what an offer reads takes minutes: a PDF, a recording, or an episode of a podcast or
  // a channel; and a file of such a kind.
  function isLong(offer: string): boolean {
    if (offer === FILE) {
      return file?.long === true;
    }
    if (looked.state !== "looked") {
      return false;
    }
    const { look } = looked;
    return offer === PAGE
      ? look.kind === "pdf" || look.kind === "recording"
      : look.kind === "followable" && look.following !== "site";
  }

  // What is under way, or why it failed, and what a subscription made could not be given.
  function addingSaid(): ReactNode {
    switch (adding.state) {
      case "idle":
        return null;
      case "asking":
        return (
          <Waiting>
            {say(adding.offer === FILE ? SENDING_FILE : adding.offer === FOLLOW ? SUBSCRIBING : READING)}
          </Waiting>
        );
      case "reading":
        return (
          <>
            <Waiting>{say(READING)}</Waiting>
            {isLong(adding.offer) && (
              <p className="add-hint">
                {say(READING_LONG)}
                <button type="button" className="quiet" onClick={openNow}>
                  {say(OPEN_NOW)}
                </button>
              </p>
            )}
            <ReadingWatch
              itemId={adding.entry.id}
              onSettled={(entry) => settled(adding.offer, entry)}
            />
          </>
        );
      case "failed":
        return (
          <p className="status failed" role="alert">
            {say(adding.offer === FOLLOW ? UNSUBSCRIBED : UNREAD)(adding.reason)}
          </p>
        );
    }
  }

  // Try a list only once ordinary discovery has finished. An address still being
  // typed must never offer a subscription made from the preceding address.
  function pageList(address: string): ReactNode {
    if (looked.state === "none" || text.trim() !== looked.address) return null;
    const takenAlready = taken.get(FOLLOW);
    if (takenAlready) {
      return <TakenMark taken={takenAlready} onOpen={() => openTaken(takenAlready)} />;
    }
    return (
      <PageFeed
        key={address}
        address={address}
        busy={busy}
        initial={pageOffer}
        onOffer={setPageOffer}
        suggest
        actions={(preview, rule) => {
          if (preview.subscribed !== null) {
            const was = { kind: "subscription", subscriptionId: preview.subscribed } as const;
            return <TakenMark taken={was} onOpen={() => openTaken(was)} />;
          }
          return (
            <>
              <FollowChoices
                folders={browsing.placer.folders}
                folder={folder}
                way={way}
                busy={busy}
                onFolder={setFolder}
                onWay={setWay}
              />
              <div className="page-buttons">
                {offerPress(FOLLOW, SUBSCRIBE, () => void follow(preview.address, rule), true)}
              </div>
            </>
          );
        }}
      />
    );
  }

  function siteFollowing(page?: string | null): ReactNode {
    switch (seeking.state) {
      case "seeking":
        return <Waiting>{say(SEEKING)}</Waiting>;
      case "found":
        return (
          <SiteFollowing
            followable={seeking.followable}
            press={followPress(seeking.followable, false)}
          />
        );
      default:
        return page ? pageList(page) : null;
    }
  }

  function lookShown(look: Look): ReactNode {
    switch (look.kind) {
      case "article":
        return (
          <>
            <ArticlePreview look={look} />
            <div className="add-actions">{pagePress(look.address, READ_THIS)}</div>
            {siteFollowing(look.address)}
          </>
        );
      case "pdf":
      case "recording":
        return (
          <>
            <FilePreview look={look} />
            <div className="add-actions">{pagePress(look.address, READ_THIS)}</div>
            {siteFollowing()}
          </>
        );
      case "followable":
        return (
          <>
            <FollowablePreview
              followable={look}
              entryPress={(entry) =>
                offerPress(entryOffer(entry), READ_ENTRY, () =>
                  read(entryOffer(entry), () => importLink(entry.address)),
                )
              }
            />
            {look.subscribed === null && !taken.has(FOLLOW) && (
              <FollowChoices
                folders={browsing.placer.folders}
                folder={folder}
                way={way}
                busy={busy}
                onFolder={setFolder}
                onWay={setWay}
              />
            )}
            <div className="add-actions">{followPress(look, true)}</div>
          </>
        );
      case "untold":
        return (
          <>
            <div className="add-untold">
              <p className="add-untold-reason">{say(UNTOLD)(look.reason)}</p>
              {look.address !== null && <p>{say(READ_ANYWAY_HINT)}</p>}
            </div>
            <div className="add-actions">
              <button type="button" onClick={() => close(false)}>
                {say(CANCEL)}
              </button>
              <button
                type="button"
                aria-disabled={busy}
                onClick={() => !busy && lookAtText(text, true)}
              >
                {say(RETRY)}
              </button>
              {look.address !== null && pagePress(look.address, READ_ANYWAY)}
            </div>
            {siteFollowing(look.address)}
          </>
        );
    }
  }

  function given(): ReactNode {
    if (file !== undefined) {
      return (
        <div className="look-card add-file">
          <Sign of="upload" />
          <span dir="auto">{file.name}</span>
        </div>
      );
    }
    switch (looked.state) {
      case "none":
        return (
          <>
            <div className="add-drop">
              <p>{say(dropping ? LET_GO : DROP_HERE)}</p>
              <button type="button" onClick={() => fileField.current?.click()}>
                {say(CHOOSE_FILE)}
              </button>
            </div>
            <p className="add-takes">{say(TAKES)}</p>
          </>
        );
      case "looking":
        return (
          <>
            <Waiting>{say(LOOKING)}</Waiting>
            <div className="add-actions">
              <button type="button" onClick={() => close(false)}>
                {say(CANCEL)}
              </button>
            </div>
          </>
        );
      case "unlooked": {
        const readable = webAddress(looked.address);
        return (
          <>
            <div className="add-untold">
              <p className="add-untold-reason" role="alert">
                {say(UNLOOKED)(looked.reason)}
              </p>
              {readable !== null && <p>{say(READ_ANYWAY_HINT)}</p>}
            </div>
            <div className="add-actions">
              <button
                type="button"
                aria-disabled={busy}
                onClick={() => !busy && lookAtText(looked.address)}
              >
                {say(RETRY)}
              </button>
              {readable !== null && pagePress(readable, READ_ANYWAY)}
            </div>
          </>
        );
      }
      case "looked":
        return lookShown(looked.look);
    }
  }

  return createPortal(
    <dialog
      ref={dialog}
      className="add-panel"
      aria-labelledby={titleId}
      data-dropping={dropping}
      onKeyDown={onKeyDown}
      onCancel={(event) => {
        event.preventDefault();
        close(false);
      }}
      onClose={() => open && close(false)}
      onDragEnter={draggedOver}
      onDragOver={draggedOver}
      onDragLeave={dragLeft}
      onDrop={dropped}
    >
      {open && (
        <>
          <div className="add-head">
            <h2 id={titleId}>{say(TITLE)}</h2>
            <button
              type="button"
              className="icon"
              aria-label={say(CLOSE)}
              title={say(CLOSE)}
              onClick={() => close(false)}
            >
              <Sign of="close" />
            </button>
          </div>
          <form className="add-field" onSubmit={submitted}>
            <input
              ref={field}
              type="text"
              inputMode="url"
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              aria-label={say(ADDRESS)}
              placeholder={say(PASTE)}
              value={text}
              readOnly={busy}
              onChange={changed}
              onPaste={() => {
                pasted.current = true;
                setTimeout(() => (pasted.current = false));
              }}
            />
          </form>
          {/* Out of Tab's round: 选择文件… opens it. */}
          <input
            ref={fileField}
            type="file"
            hidden
            tabIndex={-1}
            accept={UPLOADABLE}
            onChange={chosenFile}
          />
          {given()}
          {refusedDrop !== undefined && (
            <p className="status failed" role="alert">
              {say(refusedDrop)}
            </p>
          )}
          <div className="add-said" role="status">
            {addingSaid()}
          </div>
        </>
      )}
    </dialog>,
    document.body,
  );
}
