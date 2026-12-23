import createClient from "openapi-fetch";
import { SERVICE_UNREACHED, SIGN_IN_ENDED } from "./commonwords";
import type { components, paths } from "./protocol";
import { reasonOf } from "./loading";
import { wordsNow, type Words } from "./words";

type Schemas = components["schemas"];
export type ItemEntry = Schemas["ItemEntry"];
export type Marking = Schemas["Marking"];
export type MarkedEntry = Schemas["MarkedEntry"];
export type MarkKind = Schemas["MarkKind"];
export type ItemDocument = Schemas["DocumentView"];
export type Speakers = Schemas["SpeakersView"];
export type Block = ItemDocument["blocks"][number];
export type Mark = Schemas["Paragraph"]["marks"][number];
export type Place = Block["places"][number];
export type PagePlace = Schemas["PagePlace"];
export type TimePlace = Schemas["TimePlace"];
export type Style = Schemas["Style"];
export type Digest = Schemas["DigestView"];
export type DigestStyle = Schemas["DigestStyle"];
export type StyleOffer = Schemas["DigestStyleView"];
// A built-in style is sent without instructions: openapi-fetch's type of a request's body
// refuses every value of a property that can only be null, as theirs is in the protocol.
export type ChosenStyle = Omit<Schemas["RecipeChoice"], "instructions"> | Schemas["CustomChoice"];
export type Anchor = Schemas["Anchor"];
export type Statement = Schemas["Statement"];
export type Translation = Schemas["TranslationView"];
export type ModelsOffered = Schemas["ModelsView"];
export type Preferences = Schemas["Preferences"];
export type ReasoningEffort = Schemas["ReasoningEffort"];
// A null restores the default for just the model named in this change.
export type PreferencesChange = Partial<Omit<Preferences, "chat_efforts">> & {
  chat_efforts?: Record<string, ReasoningEffort | null>;
};
export type ReadingLanguages = Schemas["LanguagesView"];
export type TranslatedBlock = Schemas["TranslatedBlock"];
export type Segment = Schemas["Segment"];
export type PageBlocks = Schemas["PageBlocks"];
export type Conversation = Schemas["Conversation"];
export type Turn = Schemas["Turn"];
export type Passage = Schemas["Passage"];
export type Standing = Schemas["Found"] | Schemas["Lost"];
export type Revision = Schemas["Revision"];
export type ItemRevisions = Schemas["ItemRevisions"];
export type Highlight = Schemas["HighlightView"];
export type ItemHighlights = Schemas["ItemHighlights"];
export type NoteEntry = Schemas["NoteEntry"];
export type Note = Schemas["NoteView"];
export type NoteDraft = Schemas["NoteDraft"];
export type LinkedPassage = Schemas["LinkedPassage"];
export type Subscription = Schemas["SubscriptionView"];
export type PageLook = Schemas["PageLook"];
export type PageRule = NonNullable<PageLook["rule"]>;
export type Follows = Schemas["Follows"];
export type Way = Schemas["Way"];
export type Poll = Subscription["poll"];
export type Posting = Schemas["PostingView"];
export type Admission = Posting["admission"];
export type Media = Schemas["Media"];
export type Folder = Schemas["FolderView"];
export type Placing = Schemas["Placing"];
// An item read in, and how its flash stands: not written, waiting in the queue, being written,
// written, or failed.
export type ItemFlash = Schemas["ItemFlash"];
export type Flash = ItemFlash["flash"];
export type FlashCause = Schemas["FlashCause"];
export type ArticleLook = Schemas["ArticleLook"];
export type PdfLook = Schemas["PdfLook"];
export type RecordingLook = Schemas["RecordingLook"];
export type FollowableLook = Schemas["FollowableLook"];
export type UntoldLook = Schemas["UntoldLook"];
export type Following = Schemas["Following"];
export type LatestEntry = Schemas["LatestEntry"];
// What a look tells an address is, and the feed it finds for one: the protocol lists these as
// the answers of the two requests, which the generated types give whole.
export type Look = ArticleLook | PdfLook | RecordingLook | FollowableLook | UntoldLook;
export type FollowingLook = FollowableLook | UntoldLook;
export type Account = Schemas["AccountView"];
// Whom the service serves this browser: one person, where accounts are off; where they are on,
// nobody signed in, or an account.
export type Session = Schemas["SingleUser"] | Schemas["SignedOut"] | Schemas["SignedIn"];
export type Registration = Schemas["Registration"];
export type ListedInvite = Schemas["ListedInvite"];
export type NewInvite = Schemas["NewInvite"];
export type RefusalKind = Schemas["RefusalKind"];
// What a search found: a page of items and notes, best first, with how many of each it found.
export type Findings = Schemas["FindingsView"];
export type Found = Findings["found"][number];
export type FoundItem = Schemas["FoundItemView"];
export type FoundNote = Schemas["FoundNote"];
export type MarkedText = Schemas["MarkedText"];
export type Sought = Schemas["Sought"];
// The anchors of a passage: one at least, of one document, in the order of its blocks.
export type Anchors = [Anchor, ...Anchor[]];
// What happens while a question is answered. The protocol lists these as the items of a
// stream, which the generated types leave out, so the kinds are named here.
export type ChatEvent =
  | Schemas["Drafted"]
  | Schemas["Searched"]
  | Schemas["Answered"]
  | Schemas["Unanswered"];
type Refusal = Schemas["Failure"] | Schemas["HTTPValidationError"] | Schemas["AccountRefusal"];

const SOURCE_PATH = "/api/items/{item_id}/source" satisfies keyof paths;
const PICTURE_PATH = "/api/documents/{document_id}/pictures/{name}" satisfies keyof paths;
const ITEM_PLACE = "{item_id}";
const DOCUMENT_PLACE = "{document_id}";
const NAME_PLACE = "{name}";

const api = createClient<paths>();

// Once accounts are on, the service refuses every request with 401 whose session has ended, here
// or elsewhere, but the request that signs in, which it refuses so for a wrong name or password.
const UNAUTHORIZED = 401;
const RETRY_AFTER = "Retry-After";
const SIGNING_IN = { method: "POST", path: "/api/session" satisfies keyof paths };
const NOT_SIGNED_IN: RefusalKind = "not_signed_in";
const sessionEndings = new Set<() => void>();
// Whether the page still sends its requests; see stopSending.
let sending = true;
// The owner id of the account the page is drawn for, which goes with each of its requests, so that
// the service refuses them, as it does where the session ended, once the browser's cookie carries
// another account's session, signed in in another of its windows; none while nobody is signed in.
const PAGE_ACCOUNT = "X-Infonium-Account";
let drawnFor: string | null = null;
api.use({
  onRequest({ request }) {
    if (sending) {
      if (drawnFor !== null) {
        request.headers.set(PAGE_ACCOUNT, drawnFor);
      }
      return request;
    }
    const answer: Schemas["AccountRefusal"] = {
      detail: wordsNow(SIGN_IN_ENDED),
      kind: NOT_SIGNED_IN,
    };
    return new Response(JSON.stringify(answer), {
      status: UNAUTHORIZED,
      headers: { "Content-Type": "application/json" },
    });
  },
  onResponse({ request, response }) {
    const signingIn =
      request.method === SIGNING_IN.method && new URL(request.url).pathname === SIGNING_IN.path;
    if (response.status === UNAUTHORIZED && !signingIn) {
      sessionEndings.forEach((ended) => ended());
    }
    return undefined;
  },
});

// Names the account the page is drawn for from now on, by its owner id, or none.
export function drawPageFor(owner: string | null): void {
  drawnFor = owner;
}

// Calls the function given whenever a request is refused because the session it carried has
// ended; the function returned stops the calls.
export function onSessionEnded(ended: () => void): () => void {
  sessionEndings.add(ended);
  return () => sessionEndings.delete(ended);
}

// From now on the page sends no request of its own: each is answered at once, as the service
// answers one whose session has ended, and leaves the page no more. A page whose session ended
// stays so for the rest of its visit, as one kept open for a note's text: its requests would carry
// whatever session the browser holds next, as another account's signed in in another window.
export function stopSending(): void {
  sending = false;
}

export function isSending(): boolean {
  return sending;
}

// Where the file an item's document was read from is served: the PDF, or the recording.
export function sourceLink(itemId: string): string {
  return SOURCE_PATH.replace(ITEM_PLACE, itemId);
}

// Where the picture the library keeps of a figure of a document is served, by its name.
export function pictureLink(documentId: string, name: string): string {
  return PICTURE_PATH.replace(DOCUMENT_PLACE, documentId).replace(NAME_PLACE, name);
}

// How the target of a link in a note's Markdown begins when it leads to one of the note's
// passages; the passage's id follows.
export const PASSAGE_LINK = "passage:";

const PLACELESS: Words = { zh: "这段文字没有位置", en: "The passage has no place" };
// Between the problems the service found in a request, where it found more than one.
const PROBLEMS_APART: Words = { zh: "；", en: "; " };
const UNSUCCESSFUL: Words = { zh: "请求没有成功", en: "The request did not succeed" };
const NOTHING_SENT: Words = { zh: "服务没有送来任何内容", en: "The service sent nothing" };

// The anchors of a passage the service gave, which holds one at least.
export function anchorsOf(passage: Passage): Anchors {
  const [first, ...rest] = passage.anchors;
  if (first === undefined) {
    throw new Error(wordsNow(PLACELESS));
  }
  return [first, ...rest];
}

function refusalText(refusal: Refusal | undefined): string {
  const detail = refusal?.detail;
  if (typeof detail === "string") {
    return detail;
  }
  return (
    detail?.map((problem) => problem.msg).join(wordsNow(PROBLEMS_APART)) ??
    wordsNow(UNSUCCESSFUL)
  );
}

// The service answered a request with a status other than success, so it did nothing of what
// was asked. The status tells the kinds of refusal apart where a reader is told them apart;
// explained, whether the answer said why, as the service's own answers do and a gateway's do not;
// the kind, why an operation on accounts was refused, which a page says in its own words; for an
// attempt held back, in how many seconds it may be made again; and for a request refused as
// malformed, the fields of its body whose values the service could not take, by their names.
export class Refused extends Error {
  readonly status: number;
  readonly explained: boolean;
  readonly kind: RefusalKind | undefined;
  readonly retryAfter: number | undefined;
  readonly malformed: readonly string[];

  constructor(refusal: {
    message: string;
    status: number;
    explained: boolean;
    kind: RefusalKind | undefined;
    retryAfter: number | undefined;
    malformed: readonly string[];
  }) {
    super(refusal.message);
    this.status = refusal.status;
    this.explained = refusal.explained;
    this.kind = refusal.kind;
    this.retryAfter = refusal.retryAfter;
    this.malformed = refusal.malformed;
  }
}

// The fields of a request's body that the service could not take: each problem it found names
// its place, which ends in the field's name.
function malformedFields(problems: readonly Schemas["ValidationError"][]): string[] {
  return problems
    .map((problem) => problem.loc[problem.loc.length - 1])
    .filter((place) => typeof place === "string");
}

// What a request was answered with is a Failure where the service refused it, an AccountRefusal
// where it refused an operation on accounts, an HTTPValidationError where it found the request
// malformed, and the bare text of a page where a gateway did.
function refused(refusal: Refusal | undefined, response: Response): Refused {
  const retryAfter = Number.parseInt(response.headers.get(RETRY_AFTER) ?? "", 10);
  // A gateway's text is a string, which holds no kind and cannot be asked for one.
  const answered = typeof refusal === "object" && refusal !== null;
  const detail = refusal?.detail;
  return new Refused({
    message: refusalText(refusal),
    status: response.status,
    explained: detail !== undefined,
    kind: answered && "kind" in refusal ? refusal.kind : undefined,
    retryAfter: Number.isNaN(retryAfter) ? undefined : retryAfter,
    malformed: Array.isArray(detail) ? malformedFields(detail) : [],
  });
}

async function settled<Data>(
  request: Promise<{ data?: Data; error?: Refusal; response: Response }>,
): Promise<Data> {
  const { data, error, response } = await request;
  if (data === undefined) {
    throw refused(error, response);
  }
  return data;
}

// The statuses a gateway answers with when the service behind it does not answer. The service
// answers 502 itself where a model call failed, which a request that calls no model never
// meets, and 503 where the subscriptions' schedule has stopped, saying why.
const UNANSWERED_STATUSES: ReadonlySet<number> = new Set([502, 503, 504]);

// Whether a request that calls no model failed because the service did not answer it: a
// gateway said so, or no answer came at all.
export function isUnanswered(error: unknown): boolean {
  return error instanceof Refused
    ? UNANSWERED_STATUSES.has(error.status) && !error.explained
    : true;
}

// Why a request that calls no model failed, as the reader is told it: a service that did not
// answer is said as such rather than by the gateway's bare refusal, or the browser's words for a
// request that reached nothing, and one that refused says why in its own words.
export function requestReason(error: unknown): string {
  return error instanceof UnreachedService || (error instanceof Refused && isUnanswered(error))
    ? wordsNow(SERVICE_UNREACHED)
    : reasonOf(error);
}

// A request that answers with nothing when it succeeds.
async function done(request: Promise<{ error?: Refusal; response: Response }>): Promise<void> {
  const { error, response } = await request;
  if (!response.ok) {
    throw refused(error, response);
  }
}

// The question never reached the service: the request itself failed, before any answer.
// Any failure of a question that is neither this nor a refusal is a connection that broke.
export class UnreachedService extends Error {}

// The request is told apart from what is read after it only by the kind of its failure.
function reached<Answer>(request: Promise<Answer>): Promise<Answer> {
  return request.catch((error: unknown) => {
    throw new UnreachedService(reasonOf(error), { cause: error });
  });
}

// The events of one question, read as they arrive: each is one line of JSON.
async function* eventLines(
  request: Promise<{
    data?: ReadableStream<Uint8Array> | null;
    error?: Refusal;
    response: Response;
  }>,
): AsyncGenerator<ChatEvent> {
  const { data, error, response } = await reached(request);
  if (!response.ok) {
    throw refused(error, response);
  }
  if (data === undefined || data === null) {
    throw new Error(wordsNow(NOTHING_SENT));
  }
  const arriving = data.getReader();
  const decoder = new TextDecoder();
  let unfinished = "";
  for (;;) {
    const { done: ended, value } = await arriving.read();
    const lines = `${unfinished}${decoder.decode(value, { stream: !ended })}`.split("\n");
    // The last piece is a line only once the stream has ended; until then more of it may come.
    unfinished = ended ? "" : (lines.pop() ?? "");
    for (const line of lines) {
      if (line.trim() !== "") {
        yield JSON.parse(line) as ChatEvent;
      }
    }
    if (ended) {
      return;
    }
  }
}

export function listItems(): Promise<ItemEntry[]> {
  return settled(api.GET("/api/items"));
}

export function importLink(url: string): Promise<ItemEntry> {
  return settled(api.POST("/api/items", { body: { url } }));
}

export function importUpload(file: File): Promise<ItemEntry> {
  return settled(
    api.POST("/api/items/upload", {
      // The protocol describes the file as a string of bytes; the form carries the file.
      body: { file: file as unknown as string },
      bodySerializer: (body) => {
        const form = new FormData();
        form.append("file", body.file);
        return form;
      },
    }),
  );
}

export function readEntry(itemId: string): Promise<ItemEntry> {
  return settled(api.GET("/api/items/{item_id}", { params: { path: { item_id: itemId } } }));
}

// What an address is, told without keeping anything. A look the signal aborts is given up by the
// service as well, which hears its asker leave.
export function lookAt(address: string, signal: AbortSignal): Promise<Look> {
  return settled(api.POST("/api/look", { body: { address }, signal }));
}

// The feed subscribing to an address would subscribe to: for a web page, its site's, where the
// site keeps one; for a recording, its list, show or channel. Given up as a look is.
export function lookForFollowing(address: string, signal: AbortSignal): Promise<FollowingLook> {
  return settled(api.POST("/api/look/following", { body: { address }, signal }));
}

export function lookAtPage(
  address: string,
  rule: PageRule | null,
  dynamic: boolean,
  signal: AbortSignal,
): Promise<PageLook> {
  return settled(api.POST("/api/look/page", { body: { address, rule, dynamic }, signal }));
}

export function readDocument(itemId: string): Promise<ItemDocument> {
  return settled(
    api.GET("/api/items/{item_id}/document", { params: { path: { item_id: itemId } } }),
  );
}

// The speakers of a document, for a reader who waits for their names.
export function readSpeakers(documentId: string): Promise<Speakers> {
  return settled(
    api.GET("/api/documents/{document_id}/speakers", {
      params: { path: { document_id: documentId } },
    }),
  );
}

export function nameSpeaker(documentId: string, speaker: string, name: string): Promise<Speakers> {
  return settled(
    api.PATCH("/api/documents/{document_id}/speakers/{speaker_id}", {
      params: { path: { document_id: documentId, speaker_id: speaker } },
      body: { name },
    }),
  );
}

// The model an operation asks, as the reader chose it; none, the service's default.
function chosen(model: string | undefined) {
  return model === undefined ? {} : { model };
}

export function readModels(): Promise<ModelsOffered> {
  return settled(api.GET("/api/models"));
}

// The owner's preferences as they apply, each the owner's choice or its default.
export function readPreferences(): Promise<Preferences> {
  return settled(api.GET("/api/preferences"));
}

// Changes the preferences the change names, and answers all of them as they apply then.
export function changePreferences(change: PreferencesChange): Promise<Preferences> {
  return settled(api.PATCH("/api/preferences", { body: change }));
}

// The languages translations are made into and digests written in, in the order they are
// offered, and the one an owner who chose none reads in.
export function readReadingLanguages(): Promise<ReadingLanguages> {
  return settled(api.GET("/api/languages"));
}

// The styles a digest may be written in, in the order they are offered.
export function readDigestStyles(): Promise<StyleOffer[]> {
  return settled(api.GET("/api/digest-styles"));
}

// Each style kept for the revision on show.
export function readDigests(itemId: string, document: string): Promise<Digest[]> {
  return settled(
    api.GET("/api/items/{item_id}/digests", {
      params: { path: { item_id: itemId }, query: { document } },
    }),
  );
}

export type Collection = Schemas["Collection"];
export type WorkDigest = Schemas["WorkDigest"];

export type WorkList = Collection | "pending" | null;

export async function readCollection(documentId: string): Promise<WorkList> {
  // A reader coming back before its own request ends follows the same answer.
  const asking = assessingDocuments.get(documentId);
  if (asking) return asking;
  const { data, response, error } = await api.GET("/api/documents/{document_id}/collection", {
    params: { path: { document_id: documentId } },
  });
  if (response.status === 202) return "pending";
  if (data === undefined) throw refused(error, response);
  return data;
}

// Reopening the PDF or pressing again follows the same assessment for this revision.
const assessingDocuments = new Map<string, Promise<Collection>>();

export function assessCollection(documentId: string): Promise<Collection> {
  const pending = assessingDocuments.get(documentId);
  if (pending) return pending;
  const assessment = settled(
    api.POST("/api/documents/{document_id}/collection", {
      params: { path: { document_id: documentId }, query: { retry_single: true } },
    }),
  ).finally(() => assessingDocuments.delete(documentId));
  assessingDocuments.set(documentId, assessment);
  return assessment;
}

export function readWorkDigest(documentId: string, start: number): Promise<WorkDigest | null> {
  return settled(api.GET("/api/documents/{document_id}/works/{start}/digest", {
    params: { path: { document_id: documentId, start } },
  }));
}

const pendingWorkDigests = new Map<string, Promise<WorkDigest>>();

export function pendingWorkDigest(documentId: string, start: number): Promise<WorkDigest> | undefined {
  return pendingWorkDigests.get(`${documentId}/${start}`);
}

export function writeWorkDigest(documentId: string, start: number, model?: string): Promise<WorkDigest> {
  const pending = pendingWorkDigest(documentId, start);
  if (pending) return pending;
  const key = `${documentId}/${start}`;
  const writing = settled(api.POST("/api/documents/{document_id}/works/{start}/digest", {
    params: { path: { document_id: documentId, start }, query: chosen(model) },
  })).finally(() => pendingWorkDigests.delete(key));
  pendingWorkDigests.set(key, writing);
  return writing;
}

// How many items one request about flashes names: so many ids keep a GET's first line short,
// and the service takes no more than a hundred at once.
export const FLASHES_TOLD_AT_ONCE = 50;
const FLASHES_ASKED_AT_ONCE = 100;

function inRuns<Each>(all: readonly Each[], size: number): Each[][] {
  return Array.from({ length: Math.ceil(all.length / size) }, (_, run) =>
    all.slice(run * size, (run + 1) * size),
  );
}

// How the flash of each item named stands, in the order named, of those read in; an item not
// read in, or not the owner's, is left out.
export async function readFlashes(itemIds: readonly string[]): Promise<ItemFlash[]> {
  const told = await Promise.all(
    inRuns(itemIds, FLASHES_TOLD_AT_ONCE).map((items) =>
      settled(api.GET("/api/flashes", { params: { query: { items } } })),
    ),
  );
  return told.flat();
}

// Asks for the flashes of the items named, to be written in the background in the order named;
// one that waits, is being written or is written is left as it is, and one that failed is asked
// for again. Answers how each stands then. The items are asked for a hundred at a time, one
// request after another, so that they wait in the order named.
export async function askFlashes(itemIds: readonly string[]): Promise<ItemFlash[]> {
  const answered: ItemFlash[] = [];
  for (const items of inRuns(itemIds, FLASHES_ASKED_AT_ONCE)) {
    answered.push(...(await settled(api.POST("/api/flashes", { body: { items } }))));
  }
  return answered;
}

// A writing of a digest that failed: the style it asked, with the instructions of a custom one,
// and why it failed.
export type FailedWriting = { state: "failed"; asked: ChosenStyle; reason: string };
// What a writing of a digest comes to: the digest, written and kept, or a failure.
export type WritingEnd = { state: "written"; digest: Digest } | FailedWriting;
type DigestUnderWay = { state: "writing"; end: Promise<WritingEnd> };
// A digest asked for that the service has not kept: its writing under way, or the last one,
// which failed.
export type DigestWriting = DigestUnderWay | FailedWriting;

// Writing a digest takes a model call, so views that ask for the same revision's digest of the same
// style while one request is under way share that request. A writing that fails stays, with
// why, until the item's digest of that style is asked for again, so that a view that opens
// later shows it. The writings are kept by document, then by style.
const writingsByDocument = new Map<string, Map<DigestStyle, DigestWriting>>();

// The item's digests asked for and not kept, by style: each one's writing under way, or the last
// one, which failed.
export function digestWritings(document: string): ReadonlyMap<DigestStyle, DigestWriting> {
  return new Map(writingsByDocument.get(document));
}

// Writes the item's digest of the style chosen with the model, in place of the one of that
// style kept before.
export function writeDigest(
  itemId: string,
  document: string,
  style: ChosenStyle,
  model: string | undefined,
): DigestUnderWay {
  const writings = writingsByDocument.get(document) ?? new Map<DigestStyle, DigestWriting>();
  writingsByDocument.set(document, writings);
  const before = writings.get(style.style);
  if (before?.state === "writing") {
    return before;
  }
  const end = settled(
    api.POST("/api/items/{item_id}/digest", {
      params: { path: { item_id: itemId }, query: { ...chosen(model), document } },
      body: style,
    }),
  ).then(
    (digest): WritingEnd => ({ state: "written", digest }),
    (error: unknown): WritingEnd => ({ state: "failed", asked: style, reason: reasonOf(error) }),
  );
  end.then((ended) => {
    if (ended.state === "written") {
      writings.delete(style.style);
    } else {
      writings.set(style.style, ended);
    }
  });
  const writing: DigestUnderWay = { state: "writing", end };
  writings.set(style.style, writing);
  return writing;
}

export function readTranslation(itemId: string): Promise<Translation> {
  return settled(
    api.GET("/api/items/{item_id}/translation", { params: { path: { item_id: itemId } } }),
  );
}

// Starts the translation with the model unless it is under way, done or unneeded; one that
// stopped goes on with it.
export function ensureTranslation(itemId: string, model: string | undefined): Promise<Translation> {
  return settled(
    api.PUT("/api/items/{item_id}/translation", {
      params: { path: { item_id: itemId }, query: chosen(model) },
    }),
  );
}

export function translateAnew(itemId: string, model: string | undefined): Promise<Translation> {
  return settled(
    api.POST("/api/items/{item_id}/translation", {
      params: { path: { item_id: itemId }, query: chosen(model) },
    }),
  );
}

export function retranslateBlock(
  itemId: string,
  blockNumber: number,
  model: string | undefined,
): Promise<TranslatedBlock> {
  return settled(
    api.POST("/api/items/{item_id}/translation/blocks/{block_number}", {
      params: { path: { item_id: itemId, block_number: blockNumber }, query: chosen(model) },
    }),
  );
}

// Where the web page an item was read from is served for this app to show in a frame, and where
// the blocks of its document stand in it.
export function readPageBlocks(itemId: string): Promise<PageBlocks> {
  return settled(
    api.GET("/api/items/{item_id}/page/blocks", {
      params: { path: { item_id: itemId }, query: { origin: location.origin } },
    }),
  );
}

export function readItemConversation(itemId: string): Promise<Conversation> {
  return settled(
    api.GET("/api/items/{item_id}/conversation", { params: { path: { item_id: itemId } } }),
  );
}

export function askAboutItem(
  itemId: string,
  text: string,
  model: string | undefined,
): AsyncGenerator<ChatEvent> {
  return eventLines(
    api.POST("/api/items/{item_id}/conversation", {
      params: { path: { item_id: itemId }, query: chosen(model) },
      body: { text },
      parseAs: "stream",
    }),
  );
}

export function forgetItemConversation(itemId: string): Promise<void> {
  return done(
    api.DELETE("/api/items/{item_id}/conversation", { params: { path: { item_id: itemId } } }),
  );
}

export function readLibraryConversation(): Promise<Conversation> {
  return settled(api.GET("/api/conversation"));
}

export function askAboutLibrary(text: string, model: string | undefined): AsyncGenerator<ChatEvent> {
  return eventLines(
    api.POST("/api/conversation", {
      params: { query: chosen(model) },
      body: { text },
      parseAs: "stream",
    }),
  );
}

export function forgetLibraryConversation(): Promise<void> {
  return done(api.DELETE("/api/conversation"));
}

export function canReleaseSource(itemId: string, document: string): Promise<boolean> {
  return settled(api.GET("/api/items/{item_id}/release", {
    params: { path: { item_id: itemId }, query: { document } },
  }));
}

export type ReleaseReceipt = Schemas["ReleaseReceipt"];

export function releaseSource(
  itemId: string,
  capture: Schemas["ArchiveLookup"] | Schemas["ArchiveCapture"],
): Promise<ReleaseReceipt> {
  return settled(
    api.POST("/api/items/{item_id}/release", {
      params: { path: { item_id: itemId }, query: { receipt: true } },
      body: capture,
    }),
  );
}

export function restoreSource(itemId: string, document: string): Promise<void> {
  return done(
    api.POST("/api/items/{item_id}/source/restore", {
      params: { path: { item_id: itemId } },
      body: { document },
    }),
  );
}

export function readAgain(itemId: string): Promise<ItemEntry> {
  return settled(
    api.POST("/api/items/{item_id}/reading", { params: { path: { item_id: itemId } } }),
  );
}

export async function downloadOfflineBook(itemId: string): Promise<void> {
  const book = await settled(api.GET("/api/items/{item_id}/offline", {
    params: { path: { item_id: itemId } }, parseAs: "blob",
  }));
  const address = URL.createObjectURL(book);
  const link = document.createElement("a");
  link.href = address;
  link.download = `infonium-${itemId}.html`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(address), 1000);
}

export function readRevisions(itemId: string): Promise<ItemRevisions> {
  return settled(
    api.GET("/api/items/{item_id}/revisions", { params: { path: { item_id: itemId } } }),
  );
}

export function readRevisionDocument(itemId: string, revision: number): Promise<ItemDocument> {
  return settled(
    api.GET("/api/items/{item_id}/revisions/{number}/document", {
      params: { path: { item_id: itemId, number: revision } },
    }),
  );
}

// A page of the owner's items, notes or both that hold every word of the query, from the place
// given on; the signal abandons a search that another has taken the place of.
export function searchLibrary(
  query: string,
  kind: Sought,
  offset: number,
  signal: AbortSignal,
): Promise<Findings> {
  return settled(
    reached(api.GET("/api/search", { params: { query: { query, kind, offset } }, signal })),
  );
}

// Where a passage of any revision of the item stands in the document the item holds now.
export function readStanding(itemId: string, passage: Passage): Promise<Standing> {
  return settled(
    api.POST("/api/items/{item_id}/standing", {
      params: { path: { item_id: itemId } },
      body: passage,
    }),
  );
}

export function readHighlights(itemId: string): Promise<Highlight[]> {
  return settled(
    api.GET("/api/items/{item_id}/highlights", { params: { path: { item_id: itemId } } }),
  );
}

export function makeHighlight(
  itemId: string,
  passage: Passage,
  comment: string,
): Promise<Highlight> {
  return settled(
    api.POST("/api/items/{item_id}/highlights", {
      params: { path: { item_id: itemId } },
      body: { passage, comment },
    }),
  );
}

export function commentHighlight(
  itemId: string,
  highlightId: string,
  text: string,
): Promise<Highlight> {
  return settled(
    api.PUT("/api/items/{item_id}/highlights/{highlight_id}/comment", {
      params: { path: { item_id: itemId, highlight_id: highlightId } },
      body: { text },
    }),
  );
}

export function removeHighlight(itemId: string, highlightId: string): Promise<void> {
  return done(
    api.DELETE("/api/items/{item_id}/highlights/{highlight_id}", {
      params: { path: { item_id: itemId, highlight_id: highlightId } },
    }),
  );
}

// Every item that has highlights, with them.
export function readLibraryHighlights(): Promise<ItemHighlights[]> {
  return settled(api.GET("/api/highlights"));
}

// The requests about notes tell a request that reached no service from a refusal, as a reader
// is told the two apart: the text is kept once the service is back, and not after it refused.
export function listNotes(): Promise<NoteEntry[]> {
  return settled(reached(api.GET("/api/notes")));
}

// Keeps a new note. One made as the page is left is sent so that the request outlives the page,
// as rewriteNote's is.
export function writeNote(draft: NoteDraft, leaving = false): Promise<Note> {
  return settled(reached(api.POST("/api/notes", { body: draft, keepalive: leaving })));
}

export function readNote(noteId: string): Promise<Note> {
  return settled(
    reached(api.GET("/api/notes/{note_id}", { params: { path: { note_id: noteId } } })),
  );
}

// Puts the draft in place of what the note held, unless the note holds an edition as late as
// the draft's. A draft sent as the page is left is sent so that the request outlives the page;
// the browser refuses such a request above 64 KiB.
export function rewriteNote(noteId: string, draft: NoteDraft, leaving = false): Promise<Note> {
  return settled(
    reached(
      api.PUT("/api/notes/{note_id}", {
        params: { path: { note_id: noteId } },
        body: draft,
        keepalive: leaving,
      }),
    ),
  );
}

// Pins the note, or unpins it, and answers it as the list of notes gives it. A note pinned
// already keeps when it was pinned; neither changes the note's text, its edition or when it was
// changed, so a writer of the note goes on from the edition it holds.
export function pinNote(noteId: string, pinned: boolean): Promise<NoteEntry> {
  return settled(
    reached(
      api.PUT("/api/notes/{note_id}/pinned", {
        params: { path: { note_id: noteId } },
        body: { pinned },
      }),
    ),
  );
}

export function removeNote(noteId: string): Promise<void> {
  return done(
    reached(api.DELETE("/api/notes/{note_id}", { params: { path: { note_id: noteId } } })),
  );
}

// The reader has the item's document on show; the first time is kept as when it was seen.
export function seeItem(itemId: string): Promise<ItemEntry> {
  return settled(api.PUT("/api/items/{item_id}/seen", { params: { path: { item_id: itemId } } }));
}

// Gives an item the mark later or archive in place of the one it has, which sees it, or clears
// its mark (null); answered with the item after, and its marking as the service held it before.
// An item in the trash is refused (409).
export function markItem(itemId: string, mark: MarkKind | null): Promise<MarkedEntry> {
  return settled(
    api.PUT("/api/items/{item_id}/mark", {
      params: { path: { item_id: itemId } },
      body: { mark },
    }),
  );
}

// Puts an item's mark and when it was seen back as they were, as 撤销 does.
export function putMarkBack(itemId: string, before: Marking): Promise<ItemEntry> {
  return settled(
    api.PUT("/api/items/{item_id}/marking", {
      params: { path: { item_id: itemId } },
      body: before,
    }),
  );
}

// Moves an item to the trash, which sees it; and restores one from it, as it was.
export function trashItem(itemId: string): Promise<ItemEntry> {
  return settled(api.PUT("/api/items/{item_id}/trash", { params: { path: { item_id: itemId } } }));
}

export function restoreItem(itemId: string): Promise<ItemEntry> {
  return settled(
    api.DELETE("/api/items/{item_id}/trash", { params: { path: { item_id: itemId } } }),
  );
}

// One moved to the trash again since the question is refused (412), as is one being read
// or about which a question is being answered (409).
export function deleteItem(itemId: string, trashed: string): Promise<void> {
  return done(
    api.DELETE("/api/items/{item_id}", {
      params: { path: { item_id: itemId }, query: { trashed } },
    }),
  );
}

// The items in the trash, the one moved there last first.
export function listTrash(): Promise<ItemEntry[]> {
  return settled(api.GET("/api/trash"));
}

// Deletes for good the items named that are in the trash, and no other; answered with those named
// that the library still holds, as one being read.
export function deleteFromTrash(items: Record<string, string>): Promise<ItemEntry[]> {
  return settled(api.POST("/api/trash/deletions", { body: { items } }));
}

// The notes whose passages lie in an item, the one changed last first.
export function readCitingNotes(itemId: string): Promise<NoteEntry[]> {
  return settled(
    api.GET("/api/items/{item_id}/citing", { params: { path: { item_id: itemId } } }),
  );
}

// The subscriptions, the one added last first.
export function listSubscriptions(): Promise<Subscription[]> {
  return settled(api.GET("/api/subscriptions"));
}

// Subscribes to the feed the address leads to and admits as many of its newest postings as
// given; a new subscription follows its feed in the way given, in the folder given, both made in
// the one request. An address that leads to no feed that can be read is refused with the reason
// (400), and a folder that is no longer there as not in the library (404).
export function subscribe(
  address: string,
  admit: number,
  way: Way = "reads",
  folder: string | null = null,
  page?: PageRule,
): Promise<Subscription> {
  return settled(api.POST("/api/subscriptions", { body: { address, admit, way, folder, page } }));
}

export function exportOpml(): Promise<Blob> {
  return settled(api.GET("/api/subscriptions/opml", { parseAs: "blob" }));
}

export function importOpmlFeed(
  address: string,
  group: string | null,
  page?: PageRule,
): Promise<boolean> {
  return settled(api.POST("/api/subscriptions/opml", { body: { address, group, page } }));
}

export function changePageRule(subscriptionId: string, rule: PageRule): Promise<Subscription> {
  return settled(
    api.PUT("/api/subscriptions/{subscription_id}/page", {
      params: { path: { subscription_id: subscriptionId } },
      body: rule,
    }),
  );
}

export function readSubscription(subscriptionId: string): Promise<Subscription> {
  return settled(
    api.GET("/api/subscriptions/{subscription_id}", {
      params: { path: { subscription_id: subscriptionId } },
    }),
  );
}

// Pauses the subscription, keeping the way it follows its feed, or resumes it with the way kept.
export function pauseSubscription(subscriptionId: string, paused: boolean): Promise<Subscription> {
  return settled(
    api.PUT("/api/subscriptions/{subscription_id}/paused", {
      params: { path: { subscription_id: subscriptionId } },
      body: { paused },
    }),
  );
}

// Sets the way the subscription follows its feed: at once, or, while it is paused, once it
// resumes, which leaves it paused.
export function chooseWay(subscriptionId: string, way: Way): Promise<Subscription> {
  return settled(
    api.PUT("/api/subscriptions/{subscription_id}/way", {
      params: { path: { subscription_id: subscriptionId } },
      body: { way },
    }),
  );
}

// Starts a poll of the subscription's feed now; its end is read from the subscription.
export function pollSubscription(subscriptionId: string): Promise<Subscription> {
  return settled(
    api.POST("/api/subscriptions/{subscription_id}/poll", {
      params: { path: { subscription_id: subscriptionId } },
    }),
  );
}

// Takes every item of the subscription's postings that is read and not seen for seen now.
export function seeSubscription(subscriptionId: string): Promise<Subscription> {
  return settled(
    api.PUT("/api/subscriptions/{subscription_id}/seen", {
      params: { path: { subscription_id: subscriptionId } },
    }),
  );
}

// Removes the subscription and the list of its postings; the items it brought stay.
export function unsubscribe(subscriptionId: string): Promise<void> {
  return done(
    api.DELETE("/api/subscriptions/{subscription_id}", {
      params: { path: { subscription_id: subscriptionId } },
    }),
  );
}

// The items the subscription's count of new items counts, by their ids: those its postings stand
// for that a subscription brought, whichever it was, read and not yet seen.
export async function unseenItems(subscriptionId: string): Promise<ReadonlyMap<string, string | null>> {
  const items = await settled(
    api.GET("/api/subscriptions/{subscription_id}/unseen", {
      params: { path: { subscription_id: subscriptionId }, query: { dates: true } },
    }),
  );
  // An earlier service gives just the ids.
  return Array.isArray(items)
    ? new Map(items.map((id) => [id, null]))
    : new Map(Object.entries(items));
}

// The postings the subscription lists, the newest first: those older than the posting of the
// number given, or the newest of all, as many as the limit at most.
export function listPostings(
  subscriptionId: string,
  before: number | undefined,
  limit: number,
): Promise<Posting[]> {
  return settled(
    api.GET("/api/subscriptions/{subscription_id}/postings", {
      params: {
        path: { subscription_id: subscriptionId },
        query: before === undefined ? { limit } : { before, limit },
      },
    }),
  );
}

// Has the posting read at the reader's word: admitted now where it is not, read again where
// its item's reading failed.
export function readPosting(subscriptionId: string, number: number): Promise<Posting> {
  return settled(
    api.POST("/api/subscriptions/{subscription_id}/postings/{number}/reading", {
      params: { path: { subscription_id: subscriptionId, number } },
    }),
  );
}

// The owner's folders, the one added first first.
export function listFolders(): Promise<Folder[]> {
  return settled(api.GET("/api/folders"));
}

// Keeps a folder of the name, which no other folder of the owner's may have.
export function makeFolder(name: string): Promise<Folder> {
  return settled(api.POST("/api/folders", { body: { name } }));
}

// Gives the folder the name, which no other folder of the owner's may have.
export function renameFolder(folderId: string, name: string): Promise<Folder> {
  return settled(
    api.PATCH("/api/folders/{folder_id}", {
      params: { path: { folder_id: folderId } },
      body: { name },
    }),
  );
}

// Removes the folder; its subscriptions and items stay, in no folder.
export function dissolveFolder(folderId: string): Promise<void> {
  return done(
    api.DELETE("/api/folders/{folder_id}", { params: { path: { folder_id: folderId } } }),
  );
}

// Places every subscription and item named in the folder, or in none. The whole request is
// refused, and nothing changes, where one of them cannot be placed so.
export function place(placing: Placing): Promise<void> {
  return done(api.PUT("/api/placements", { body: placing }));
}

// The requests about accounts tell a service that does not answer from one that refuses, as the
// entrance and the settings page say each in their own words.

// Whom the service serves this browser, by the session its cookie carries.
export function readSession(): Promise<Session> {
  return settled(reached(api.GET("/api/session")));
}

// Signs in: the service answers the account, and gives the browser the session's cookie.
export function signIn(name: string, password: string): Promise<Account> {
  return settled(reached(api.POST("/api/session", { body: { name, password } })));
}

// Ends the session, and the service clears its cookie.
export function signOut(): Promise<void> {
  return done(reached(api.DELETE("/api/session")));
}

// Makes an account by an invite code and signs in to it.
export function register(registration: Registration): Promise<Account> {
  return settled(reached(api.POST("/api/accounts", { body: registration })));
}

// Gives the account a new password; its sessions on other devices end.
export function changePassword(current: string, next: string): Promise<void> {
  return done(reached(api.PUT("/api/account/password", { body: { current, new: next } })));
}

export function markWelcomed(): Promise<Account> {
  return settled(reached(api.POST("/api/account/welcomed")));
}

export function previewPluginConnection(userCode: string) {
  return settled(reached(api.POST("/api/account/plugins/preview", { body: { user_code: userCode } })));
}

export function decidePluginConnection(userCode: string, approve: boolean): Promise<void> {
  return done(reached(api.POST("/api/account/plugins/decision", {
    body: { user_code: userCode, approve },
  })));
}

export function listPluginGrants() {
  return settled(reached(api.GET("/api/account/plugins/grants")));
}

export function revokePluginGrant(id: string): Promise<void> {
  return done(reached(api.DELETE("/api/account/plugins/grants/{grant_id}", {
    params: { path: { grant_id: id } },
  })));
}

export function listInvites(): Promise<ListedInvite[]> {
  return settled(reached(api.GET("/api/invites")));
}

// A new invite code, valid for the days given, which the answer alone shows.
export function makeInvite(note: string, days: number): Promise<NewInvite> {
  return settled(reached(api.POST("/api/invites", { body: { note, days } })));
}

export function revokeInvite(inviteId: string): Promise<void> {
  return done(
    reached(
      api.DELETE("/api/invites/{invite_id}", { params: { path: { invite_id: inviteId } } }),
    ),
  );
}
