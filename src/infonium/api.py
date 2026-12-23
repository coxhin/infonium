import asyncio
import json
import logging
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from functools import cache, partial
from http import HTTPMethod, HTTPStatus
from pathlib import Path, PurePath
from tempfile import TemporaryDirectory
from threading import Event
from typing import Annotated, Any, Final, Literal
from urllib.parse import urlencode, urlsplit

import openai
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
)
from pydantic_core import PydanticCustomError
from starlette._utils import get_route_path
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import DEFAULT_EXCLUDED_CONTENT_TYPES, GZipMiddleware
from starlette.routing import compile_path

from infonium import pdf_collection, pdf_recognition, plugin_auth, plugin_items
from infonium.accesslog import ACCESS_LOGGER, ValueHidden
from infonium.accounts.account import (
    Account,
    AccountStore,
    PasswordChange,
    Registration,
    SignIn,
)
from infonium.accounts.invite import InviteDraft, ListedInvite, NewInvite
from infonium.accounts.refusal import AccountRefused, RefusalKind
from infonium.accounts.session import (
    SECURE_SESSION_COOKIE,
    SESSION_COOKIE,
    SESSION_LASTS,
    FoundSession,
    new_token,
)
from infonium.accounts.throttle import HeldBack, Throttle
from infonium.asking import UnusableTranslation
from infonium.blockholders import BLOCK_ATTRIBUTE, CELL_ATTRIBUTE
from infonium.chat import (
    Answered,
    Answering,
    ChatEvent,
    Conversation,
    ConversationBusy,
    Drafted,
    KeptTurns,
    Question,
    Searched,
    Turn,
    Unanswered,
)
from infonium.deletion import (
    SWEEP_INTERVAL,
    Deletion,
    ReadingUnderway,
    TrashSweeper,
    release_pending,
    source_release,
    write_release,
)
from infonium.digest import (
    ChosenStyle,
    Digest,
    DigestView,
    DraftDigest,
    RecipeChoice,
    digest_instructions,
    digest_view,
    grounded_sections,
)
from infonium.digest_windows import digest_for_blocks
from infonium.document import (
    HTML_MEDIA_TYPE,
    PDF_MEDIA_TYPE,
    Block,
    BlockNumber,
    Document,
    MediaType,
    SpeakerId,
    SpeakerName,
    SpeakerNumber,
    Tagged,
    error_text,
    is_recording,
    speaker_numbers,
)
from infonium.embedding import EmbeddingEngine
from infonium.finding.finder import FOUND_PER_PAGE, MOST_FOUND, Finder, FindingFailed
from infonium.finding.found import Findings, FoundItem, FoundNote, FoundPassage
from infonium.finding.hits import MarkedText
from infonium.finding.index import Holder
from infonium.finding.ranking import Sought
from infonium.flashes import FlashQueue, ItemFlash, flash_written
from infonium.folder import (
    Folder,
    FolderDraft,
    FolderName,
    FolderNameTaken,
    Folders,
    FollowsSubscription,
    Placed,
    Placing,
)
from infonium.framedpage import CONTENT_POLICY, PAGE_POLICY, FramedPage, KeptPages
from infonium.highlight import Comment, HighlightDraft, Highlights, ShownHighlight
from infonium.intake import Engines, Intake, LinkImport, NothingToReadAgain
from infonium.item_conversation import (
    ITEM_BUSY,
    ItemConversation,
    Questioned,
    answer_progress,
    item_turns,
)
from infonium.language_model import (
    MODEL_FAILURES,
    GlmEndpoint,
    LanguageModel,
    ReasoningEffort,
    UnmeteredCompletion,
    UnreachableModel,
    UnstructuredCompletion,
    background_glm_model,
    endable_glm_model,
    endable_openai_model,
    glm_model,
    openai_model,
)
from infonium.languages import (
    READING_LANGUAGES,
    ReadingLanguage,
    language_by_name,
    reading_language,
)
from infonium.library import (
    LOCAL_OWNER,
    Holding,
    Item,
    Library,
    LibraryStore,
    NotInLibrary,
    Origin,
    OwnerTransaction,
    Read,
    Reading,
    SeenItem,
    StagedSnapshot,
)
from infonium.library_conversation import (
    LIBRARY_BUSY,
    SEARCH_FAILED,
    LibraryConversation,
    library_answer_progress,
    library_shelf,
    library_turns,
)
from infonium.look import FollowingLook, Look, Looker, PageLook
from infonium.marks import (
    InTrash,
    ItemInTrash,
    Marked,
    Marking,
    MarkKind,
    Marks,
    NotInTrash,
    ReadingMark,
    TrashedAgain,
)
from infonium.medialook import looked_apart
from infonium.model_connection import Ending, Pace
from infonium.note import (
    OPENING_CHARACTERS,
    Edition,
    NoteDraft,
    NoteListing,
    Notes,
    PassageId,
    Pinning,
    PinTime,
    ShownNote,
    StaleDraft,
)
from infonium.offline import offline_book
from infonium.pagepass import (
    PassRefusal,
    PassRefused,
    WebOrigin,
    checked_pass,
    issued_pass,
    pass_key,
)
from infonium.passage import Passage, PassageNotHeld, Standing, held_passage
from infonium.preferences import (
    Defaults,
    Preferences,
    PreferenceShelf,
    applied,
)
from infonium.reasons import kept_reason, told_reason
from infonium.recipe import CUSTOM_DESCRIPTION, CUSTOM_NAME, RECIPES, DigestStyle
from infonium.refinding import standing_in
from infonium.revalidation import CACHING, NOT_KEPT, Revalidation
from infonium.revision import Revision, RevisionNumber, Revisions
from infonium.search import BlockIndex, IndexFailed, SearchQuery
from infonium.settings import Settings
from infonium.speakers.given import GivenNames
from infonium.speakers.namer import AwaitedNames, Namer
from infonium.speech import Recogniser
from infonium.subscriptions.feed import ADDRESS_CHARACTERS, UnreadableFeed
from infonium.subscriptions.opml import OpmlFeed, export_opml
from infonium.subscriptions.page_feed import PageRule
from infonium.subscriptions.poller import Poller, ScheduleStopped
from infonium.subscriptions.program import discovered_apart, polled_apart
from infonium.subscriptions.subscription import (
    AdmissionKind,
    Awaited,
    CountedSubscription,
    Deleted,
    Follows,
    FollowsChoice,
    HeldItem,
    PauseChoice,
    Poll,
    PostingNumber,
    ShownPosting,
    SubscriptionDraft,
    Subscriptions,
    Unadmitted,
    Way,
    WayChoice,
)
from infonium.translation import Progress, TranslatedBlock
from infonium.translator import TranslationNotAsked, TranslationStanding, Translator
from infonium.wayback import ArchiveRefused, releasable_source, restore_capture, verified_capture
from infonium.words import InterfaceLanguage, Words

JSON = "application/json"
# How a refusal of a malformed request is written: as FastAPI writes JSON, but for what UTF-8
# cannot hold, and without the values refused, which may be a password, as that FastAPI gives
# under its input. A number that is not finite, for which JSON has no form, is written as the
# text a request writes it as.
WRITTEN_AS = "utf-8"
UNWRITABLE_ESCAPED = "backslashreplace"
COMPACT = (",", ":")
VALUE_REFUSED = "input"
NOT_A_NUMBER = "NaN"
INFINITY = "Infinity"
NEGATIVE_INFINITY = "-Infinity"
# How many sources are read at once. A reading may hold a model on a graphics card for
# minutes, so the number is small.
READERS = 2
# How often the poller looks for the polls that are due and the postings that wait.
WATCH_SECONDS = 5
# A source is another site's bytes served from this origin; a browser that opens one treats
# it as inert and as the kind of bytes it is said to be.
SOURCE_HEADERS = {CONTENT_POLICY: "sandbox", "X-Content-Type-Options": "nosniff"}
# A picture of a document is served as a source is. Its name is the hash of its bytes, so
# what is served under it never changes, and a browser may keep it a year without asking
# again; it is one reader's, so no cache between them and infonium may keep it.
PICTURE_HEADERS = {**SOURCE_HEADERS, "Cache-Control": "private, max-age=31536000, immutable"}
# A web page an item was read from, served as a document of its own, is inert and quiet
# whoever opens its address, a frame or a tab: these headers are the first line of defence,
# and what framedpage removes from the page the second. Its sandbox gives it an origin of its
# own, wherever it is served from, which reaches no cookie or storage of infonium's and nothing
# of the reader's; in it nothing runs but infonium's agent, which talks with the reader by
# messages, and opens a link to the web in a tab that runs as a tab of its own. No plugin or
# frame runs in it, no form is sent from it, and nothing in it connects to an address. The app
# of the origin its pass names may show it in a frame, and no other site's page.
PAGE_SANDBOX = "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox"
FRAMED_BY = "frame-ancestors"
PAGE_HEADERS = {"Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff"}
# Where an item's page is served, which a pass opens, for GET and HEAD alone, with no session.
PAGE_PATH = "/api/items/{item_id}/page"
PAGE_ROUTE = compile_path(PAGE_PATH)[0]
PAGE_METHODS = frozenset({HTTPMethod.GET, HTTPMethod.HEAD})
PASS_PARAMETER = "pass"
# The server writes a line for each request, and a pass opens its page to whoever reads it there.
PASSES_HIDDEN = ValueHidden(PASS_PARAMETER)
# How many pages built for documents are kept, those asked for last; a page of a megabyte
# takes a fifth of a second to build.
PAGES_KEPT = 8
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
# What a browser tells of a request (Fetch Metadata): the site of the page that made it, and
# whether it opens a page in a tab or a frame, a navigation, or puts it in a plugin's place.
FETCH_SITE = "sec-fetch-site"
FETCH_MODE = "sec-fetch-mode"
FETCH_DEST = "sec-fetch-dest"
SAME_ORIGIN = "same-origin"
OWN_SITES = frozenset({SAME_ORIGIN, "none"})
NAVIGATE = "navigate"
IN_A_PLUGINS_PLACE = frozenset({"object", "embed"})
ORIGIN = "origin"
HOST = "host"
OTHER_SITE = "only infonium's own page may ask this of infonium"
NAMELESS_UPLOAD = "an uploaded file needs a name"
OPENAI_LOGGER = "openai"
NO_GLM_KEY = (
    "{model} is reached at GLM's endpoint with GLM's key, and INFONIUM_GLM_API_KEY is not set"
)
MODEL_AWAY = "{model} cannot be reached now; infonium's log holds why"
NOT_OFFERED = "no model is offered by the name {model}; the models are {models}"
# The most items whose flashes one request names. A list names the items of the rows it shows,
# in a few requests where they are many; so many ids keep a GET's first line well within the
# 16 KiB that a server reads of it.
MOST_FLASHES_ASKED = 100
ITEMS_NAMED = "The items whose flashes are asked about, by their ids; one id to each of them"
# What the refusals of a model are called among the reasons a value is refused.
UNOFFERED_MODEL = "unoffered_model"
UNREACHABLE_MODEL = "unreachable_model"
PAGE_PASS = (
    "The pass that GET /api/items/{item_id}/page/blocks gave in the page's address, which opens"
    " the page for a day; the page is refused with 403 where the pass is missing, forged or ended,"
    " opens another page, or is of an owner who no longer holds the item"
)
APP_ORIGIN = (
    "The origin of the app that will show the page in a frame, as its location.origin names it:"
    " the page's pass names it, and only that origin may show the page in a frame"
)
# A host of its own that serves the kept pages (settings.page_origin) serves nothing else, and no
# other host serves them.
NOT_HERE = "nothing is served here by that address"
CHOSEN_MODEL = (
    "The model to ask, one of those GET /api/models offers; without one, the owner's preference"
    " for the operation"
)
LOOKED_ADDRESS = (
    "A web address, with or without its scheme, an address written for a feed (feed:), or a"
    " route of RSSHub (rsshub://)"
)
NAMES_BETWEEN = ", "
# The longest query a search takes, in characters.
QUERY_CHARACTERS = 200
# What an ASGI server's message says of itself, and the message that the connection is gone.
MESSAGE_TYPE = "type"
DISCONNECT = "http.disconnect"
# The requests that need no session while accounts are on, which a visitor makes before signing
# in: what the session is, signing in and registering. Every other request under API_PREFIX
# needs one.
API_PREFIX = "/api/"
SESSION_PATH = "/api/session"
ACCOUNTS_PATH = "/api/accounts"
DEVICE_REQUESTS = frozenset(
    {(HTTPMethod.POST, plugin_auth.PAIRINGS), (HTTPMethod.POST, plugin_auth.TOKEN)}
)
OPEN_REQUESTS = DEVICE_REQUESTS | frozenset(
    {
        (HTTPMethod.GET, SESSION_PATH),
        (HTTPMethod.POST, SESSION_PATH),
        (HTTPMethod.POST, ACCOUNTS_PATH),
    }
)
NO_SESSION = "nobody is signed in, or the sign-in has ended"
# The owner id of the account a page of the app was drawn for, which it sends with every request
# of its own: the browser's cookie may carry another account's session by then, signed in in
# another of its windows, and the page's requests are then no longer that account's.
PAGE_ACCOUNT = "x-infonium-account"
ANOTHER_ACCOUNT = "this page was drawn for another account than the one signed in now"
ACCOUNTS_ARE_OFF = "accounts are off: infonium serves one person, who does not sign in"
ADMIN_ALONE = "only the admin may make, list and revoke invite codes"
# The cookie of a session goes with every request of infonium's own, and with a reader's
# following a link to infonium, but with no request another site's page makes; no script reads
# it, and one given over HTTPS goes over HTTPS alone.
COOKIE_PATH = "/"
COOKIE_SITES: Final = "lax"
HTTPS = "https"
SET_COOKIE = "set-cookie"
RETRY_AFTER = "retry-after"
# What a browser is told as an account signs out, or its session is found ended: to forget the
# answers it keeps, which may be the account's.
CLEAR_SITE_DATA = "clear-site-data"
KEPT_ANSWERS = '"cache"'
# The address that attempts are counted from where the server names no client, as one on a Unix
# socket does not.
UNNAMED_CLIENT = "unnamed"

settings = Settings()


@cache
def library_store() -> LibraryStore:
    return LibraryStore(settings.data_dir)


@cache
def intake() -> Intake:
    engines = Engines(
        pdf=settings.pdf_engine,
        figure_languages=settings.figure_languages,
        recogniser=Recogniser(
            base_url=settings.speech_base_url,
            api_key=settings.speech_api_key,
            model=settings.speech_model,
            socket=settings.speech_socket,
        ),
        browser=settings.browser,
        speakers=settings.speaker_engine,
    )
    return Intake(
        store=library_store(),
        readers=READERS,
        engines=engines,
        namer=namer(),
        flashes=flash_queue(),
        recognition=pdf_recognition.Recognition(
            library_store(), pdf_works_model, preference_defaults
        ),
    )


@cache
def namer() -> Namer:
    # Speakers are named by the model that translates, over connections that the service's
    # stopping cuts.
    return Namer(store=library_store(), model=partial(answering_model, settings.translation_model))


@cache
def flash_queue() -> FlashQueue:
    # Flashes are written by the model that writes an owner's digests, over connections that the
    # service's stopping cuts.
    return FlashQueue(store=library_store(), models=flash_model, defaults=preference_defaults)


@cache
def poller() -> Poller:
    return Poller(
        store=library_store(),
        intake=intake(),
        discovered=partial(discovered_apart, key=settings.rsshub_access_key),
        fetched=partial(
            polled_apart, rsshub=settings.rsshub_base_url, key=settings.rsshub_access_key
        ),
        rsshub=settings.rsshub_base_url,
        clock=partial(datetime.now, UTC),
        interval=timedelta(minutes=settings.poll_minutes),
        watch=timedelta(seconds=WATCH_SECONDS),
        browser=settings.browser,
    )


@cache
def looker() -> Looker:
    return Looker(
        store=library_store(),
        discovered=partial(discovered_apart, key=settings.rsshub_access_key),
        media_looked=looked_apart,
        rsshub=settings.rsshub_base_url,
    )


@cache
def block_index() -> BlockIndex:
    return BlockIndex(
        store=library_store(),
        engine=EmbeddingEngine(
            base_url=settings.embedding_base_url,
            api_key=settings.embedding_api_key,
            model=settings.embedding_model,
        ),
    )


@cache
def finder() -> Finder:
    return Finder(store=library_store())


@cache
def account_store() -> AccountStore:
    return AccountStore(settings.data_dir)


@cache
def throttle() -> Throttle:
    return Throttle(clock=partial(datetime.now, UTC))


def offered_models() -> list[str]:
    # The models a reader may choose, for a translation and for digests and answers, in the
    # order a reader is offered them: the one that translates unless the reader chooses
    # another, the one that writes digests and answers unless the reader chooses another,
    # then GLM's.
    return list(dict.fromkeys([settings.translation_model, settings.model, *settings.glm_models]))


def glm_endpoint(name: str) -> GlmEndpoint:
    # GLM's endpoint, for one of its models, which cannot be reached without GLM's key.
    if settings.glm_api_key is None:
        raise UnreachableModel(NO_GLM_KEY.format(model=name), MODEL_AWAY.format(model=name))
    return GlmEndpoint(
        base_url=settings.glm_base_url,
        api_key=settings.glm_api_key,
        reasoning_efforts=settings.glm_reasoning_efforts,
        pace=glm_pace(),
    )


@cache
def glm_pace() -> Pace:
    # One pace for every request to GLM's endpoint, of translations, digests and answers alike.
    return Pace(requests_per_minute=settings.glm_requests_per_minute)


@cache
def language_model(name: str) -> LanguageModel:
    # A model at the endpoint that serves it: one of GLM's at GLM's endpoint, any other at
    # the endpoint that a client of the openai package finds by itself.
    if name in settings.glm_models:
        return glm_model(name=name, endpoint=glm_endpoint(name))
    return openai_model(name=name, wire_api=settings.wire_api)


@cache
def answering_model(name: str) -> LanguageModel:
    # The same model, over connections that are cut where a reader leaves, or the service stops.
    if name in settings.glm_models:
        return endable_glm_model(name=name, endpoint=glm_endpoint(name))
    return endable_openai_model(name=name, wire_api=settings.wire_api)


@cache
def flash_model(name: str) -> LanguageModel:
    # The same model, for the flashes that wait in their queue: one of GLM's takes the turns of
    # the endpoint's pace that no reader's request waits for.
    if name in settings.glm_models:
        return background_glm_model(name=name, endpoint=glm_endpoint(name))
    return endable_openai_model(name=name, wire_api=settings.wire_api)


@cache
def pdf_works_model(background: bool = False) -> LanguageModel:
    # Recognition has its own fixed endpoint, even when the GLM models offered
    # for digests have been customised. Never route a missing key to another provider.
    name = "glm-5.3-flash"
    make = background_glm_model if background else glm_model
    return make(name=name, endpoint=glm_endpoint(name))


@cache
def answering() -> Answering:
    return Answering()


@cache
def translator() -> Translator:
    return Translator(store=library_store(), models=language_model)


def deletion() -> Deletion:
    # Made when it is needed, of the service's workers as they are then.
    return Deletion(
        store=library_store(),
        intake=intake(),
        poller=poller(),
        translator=translator(),
        index=block_index(),
        answering=answering(),
        pages=kept_pages(),
    )


@cache
def trash_sweeper() -> TrashSweeper:
    return TrashSweeper(
        store=library_store(),
        deletion=deletion,
        clock=partial(datetime.now, UTC),
        interval=SWEEP_INTERVAL,
    )


@asynccontextmanager
async def running(service: FastAPI) -> AsyncIterator[None]:
    # infonium's own records are kept from INFO up, and written by the root logger to standard
    # error. The server sets up only its own loggers, which pass nothing on to the root, so
    # none of its lines is written twice.
    logging.basicConfig()
    logging.getLogger(__package__).setLevel(logging.INFO)
    logging.getLogger(ACCESS_LOGGER).addFilter(PASSES_HIDDEN)
    # The openai client says at INFO when it sends a request again; a slow answer is
    # explained by that beside the times of each request.
    logging.getLogger(OPENAI_LOGGER).setLevel(logging.INFO)
    if settings.accounts:
        # The accounts' tables are made, and the hash that a name without an account is proven
        # against, before the first request.
        account_store()
    namer().resume()
    intake().resume()
    flash_queue().resume()
    translator().resume()
    block_index().resume()
    finder().resume()
    poller().start()
    trash_sweeper().start()
    yield
    # The trash's deletions hold every other worker's turn, so they stop first; the poller hands
    # postings to the intake, so it stops next, and the library is closed last.
    trash_sweeper().close()
    poller().close()
    block_index().close()
    finder().close()
    intake().close()
    flash_queue().close()
    namer().close()
    translator().close()
    if settings.accounts:
        account_store().close()
    library_store().close()


class AccountRefusal(BaseModel):
    # An operation on accounts that was refused, and why: in a sentence, and by its kind, for a
    # reader to say in its own words.
    detail: str
    kind: RefusalKind


def account_refusals(*statuses: HTTPStatus) -> dict[int | str, dict[str, Any]]:
    return {status: {"model": AccountRefusal} for status in statuses}


# While accounts are on, every request but those of OPEN_REQUESTS is refused so where it carries
# no session that lasts.
app = FastAPI(
    title="infonium", lifespan=running, responses=account_refusals(HTTPStatus.UNAUTHORIZED)
)
# An answer is compressed once its version is named, by what the service gives of it.
# A PDF is sent as its bytes are: its streams are compressed already, and the reader's viewer
# fetches it in parts, which it does only of a file sent uncompressed.
app.add_middleware(Revalidation)
app.add_middleware(
    GZipMiddleware, exclude_content_types=(*DEFAULT_EXCLUDED_CONTENT_TYPES, PDF_MEDIA_TYPE)
)


class Failure(BaseModel):
    detail: str


class NamelessUpload(Exception):
    pass


class Media(StrEnum):
    # What an item is read as: told by the media type of the document it holds, or, while it
    # holds none, of the file its reading keeps as it arrived. HTML is a web article, a PDF is
    # a PDF, and sound or film is a recording.
    WEB = "web"
    PDF = "pdf"
    RECORDING = "recording"


# The media of an item by the media type of a web page's or a PDF's file; a recording's is
# told by its beginning.
MEDIA_OF_TYPES = {HTML_MEDIA_TYPE: Media.WEB, PDF_MEDIA_TYPE: Media.PDF}


def media_of(media_type: str | None) -> Media | None:
    # What an item is read as, by the media type of the file kept of its source; none where
    # no file is kept, or where the file is of another kind.
    match media_type:
        case str() if is_recording(media_type):
            return Media.RECORDING
        case str():
            return MEDIA_OF_TYPES.get(media_type)
        case _:
            return None


class ItemEntry(BaseModel):
    # An item as a list shows it. It was seen when its reader first had its document on show,
    # marked it or moved it to the trash; an item that a subscription brought, that is read and
    # was not seen yet, is new to its reader. Its media is none while no file of it has arrived,
    # or where the file is of another kind. Its folder is its subscription's while it follows
    # its subscription, and that of its own placement otherwise. Its mark is later or archive,
    # with when it was set, or none; while it is in the trash, the trash says when it was moved
    # there and when the service deletes it for good.
    id: str
    origin: Origin
    reading: Reading
    seen: AwareDatetime | None
    media: Media | None
    folder: str | None
    mark: ReadingMark | None
    trash: InTrash | None


class MarkChoice(BaseModel):
    # The mark an item takes, or none to clear the one it has.
    mark: MarkKind | None


# The most items one request names to delete for good, far more than a trash is likely to hold:
# each id named costs the request a turn of the workers and a transaction, deleted or not.
MOST_DELETED_AT_ONCE = 5000
# An item's id, as item_identity makes it.
ItemId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class TrashDeletion(BaseModel):
    # Each item the question named and when it was moved there. Earlier clients sent only ids.
    items: (
        Annotated[dict[ItemId, AwareDatetime], Field(max_length=MOST_DELETED_AT_ONCE)]
        | Annotated[list[ItemId], Field(max_length=MOST_DELETED_AT_ONCE)]
    )


class MarkedEntry(BaseModel):
    # An item as marking it left it, and its marking as the service held it before, which taking
    # the marking back puts back.
    entry: ItemEntry
    before: Marking


class SpeakersView(BaseModel):
    # The speakers of a recording by the names they go by, none where they are not told apart.
    # A speaker nobody has named goes by a number, which their name holds in the words the models
    # are told; the numbers are given apart as well, for a reader to say in its own language.
    # While names are awaited, a model is being asked who they are, and they may come to go by
    # others.
    names: dict[SpeakerId, SpeakerName]
    numbers: dict[SpeakerId, SpeakerNumber]
    awaited: bool


class DocumentView(BaseModel):
    # The media type is that of the source kept beside the document, which says what a
    # reader can show of it: a page, the pages of a file, or a recording.
    archive_url: str | None = Field(default=None, exclude_if=lambda address: address is None)
    id: str
    media_type: MediaType
    blocks: list[Block]
    speakers: SpeakersView


class SpeakerNaming(BaseModel):
    # The name a reader gives a speaker.
    name: SpeakerName


class DigestStyleView(BaseModel):
    # A style a reader may choose a digest in, with its name and what its digest holds in each
    # interface language; a custom one is written by the reader's own instructions.
    id: DigestStyle
    name: Words
    description: Words
    custom: bool


class LanguageView(BaseModel):
    # A reading language: its name, which the models are told and the interface offers; its
    # tag of BCP 47, which marks text written in it; and its name in each interface language,
    # which a sentence of the interface names it by.
    name: str
    tag: str
    interface_names: Words


class LanguagesView(BaseModel):
    # The reading languages, in the order a reader is offered them, and the one an owner who
    # chose none reads in, by its name.
    languages: list[LanguageView]
    default: str


class TranslationView(BaseModel):
    # How far the translation of a document into a language has come, and the blocks
    # translated so far, in the order of the document. A block that is not among them is
    # shown as its source: one that is not translated yet, and one that never is, such as
    # a listing or a formula. The tokens are what the translation has taken of its models so
    # far, blocks translated again included. The blocks to translate are the numbers of the
    # document's blocks that a translation translates, in order, whatever its progress: the
    # rest are never translated.
    document: str
    language: LanguageView
    progress: Progress
    input_tokens: int
    output_tokens: int
    blocks: list[TranslatedBlock]
    blocks_to_translate: list[BlockNumber]


def offered_model(name: str) -> str:
    offered = offered_models()
    if name not in offered:
        raise PydanticCustomError(
            UNOFFERED_MODEL, NOT_OFFERED.format(model=name, models=NAMES_BETWEEN.join(offered))
        )
    return name


def is_ready(name: str) -> bool:
    # Whether infonium has what it needs to reach the model: one of GLM's needs GLM's key.
    return name not in settings.glm_models or settings.glm_api_key is not None


def reachable_model(name: str) -> str:
    # A model an owner may prefer: one offered, which infonium can reach.
    if not is_ready(offered_model(name)):
        raise PydanticCustomError(UNREACHABLE_MODEL, NO_GLM_KEY.format(model=name))
    return name


# The model a reader chose for what an operation asks of a model; none, the owner's
# preference.
ChosenModel = Annotated[
    Annotated[str, AfterValidator(offered_model)] | None, Query(description=CHOSEN_MODEL)
]


class LookAsked(BaseModel):
    # An address a reader asks a look at, as long as an address a subscription keeps may be. It
    # is sent in the request's body, as an address to read or to subscribe to is: an address may
    # hold a secret, as a private feed's does, which a log of requests would keep from its line.
    address: Annotated[
        str,
        Field(min_length=1, max_length=ADDRESS_CHARACTERS, description=LOOKED_ADDRESS),
    ]


class PageLookAsked(LookAsked):
    # With no rule, find a list of articles in the static or rendered page.
    rule: PageRule | None = None
    dynamic: StrictBool = False


def checked_efforts(
    choices: dict[str, ReasoningEffort | None],
) -> dict[str, ReasoningEffort | None]:
    for name, effort in choices.items():
        reachable_model(name)
        if effort is not None and effort not in settings.chat_efforts(name):
            raise PydanticCustomError(
                "unsupported_effort",
                "{model} does not offer {effort} reasoning in chat",
                {"model": name, "effort": effort},
            )
    return choices


class PreferencesChange(BaseModel):
    # The preferences a change names, each to the value it gives, the others as they were; one
    # given as null is unchosen, and follows its default again. A preference it does not know
    # is refused, as a value not offered is, and so is anything but true or false for whether
    # opening translates and whether the flashes of what subscriptions bring are written.
    model_config = ConfigDict(extra="forbid")

    interface_language: InterfaceLanguage | None = None
    reading_language: Annotated[str, AfterValidator(language_by_name)] | None = None
    translation_model: Annotated[str, AfterValidator(reachable_model)] | None = None
    answering_model: Annotated[str, AfterValidator(reachable_model)] | None = None
    chat_efforts: (
        Annotated[dict[str, ReasoningEffort | None], AfterValidator(checked_efforts)] | None
    ) = None
    translate_on_opening: StrictBool | None = None
    auto_flash: StrictBool | None = None
    auto_pdf_works: StrictBool | None = None


def preference_defaults() -> Defaults:
    usable = [name for name in offered_models() if is_ready(name)]
    return Defaults(
        reading_language=settings.language,
        translation_model=settings.translation_model,
        answering_model=settings.model,
        usable_models=usable,
        chat_efforts={name: settings.chat_efforts(name) for name in usable},
    )


class ModelView(BaseModel):
    # A model a reader may choose, and whether infonium has what it needs to reach it: one
    # of GLM's needs GLM's key.
    name: str
    ready: bool
    chat_efforts: list[ReasoningEffort]
    default_chat_effort: ReasoningEffort | None


class ModelsView(BaseModel):
    # The models a reader may choose, in the order a reader is offered them, and those asked
    # where neither a request nor the owner's preferences choose one: the one that translates
    # a document, and the one that writes digests, answers questions and translates one block
    # again.
    models: list[ModelView]
    translation: str
    answering: str


class PageBlocks(BaseModel):
    # Where the web page an item's document was read from is served, and where the document's
    # blocks stand in it.
    address: str = Field(
        description=(
            "Where the page is served for the app of the origin asked for, with a pass that opens"
            " it for a day, on the host of its own that serves kept pages where there is one, and"
            " otherwise on this one. The page runs in a sandbox that gives it an origin of its"
            " own, and runs nothing but infonium's agent, which says hello to the frame's parent"
            " and then talks with it by messages over the port it is given."
        )
    )
    block_attribute: str = Field(
        description=(
            "The name of the attribute that marks, in the served page, the element that holds"
            " the whole text of one block that is not a table, and nothing else a reader or the"
            " rest of the page needs. Its value is the block's number, and one element at most"
            " carries a number. The element's content may be replaced by the block's"
            " translation, and the element may be scrolled to. It holds no picture, control,"
            " formula, image map or stylesheet, and no words for a browser without scripts."
            " The links, emphasis and line breaks inside it are part of the block's text, and"
            " the translation's marks and line breaks stand for them; a line break in the text"
            " or the translation is written into the page as a br element. Words that the page"
            " shows struck out are not part of the block's text, and go when the content is"
            " replaced, as they are left out of the text a reader reads. A place inside the"
            " element that the page's own links lead to, an element with an id, goes too: those"
            " links then lead nowhere. Where a block's text is only part of an element, the"
            " marked element is an infonium-run element added around that text, laid out"
            " inline."
        )
    )
    cell_attribute: str = Field(
        description=(
            "The name of the attribute that marks, in the served page, each cell of a table"
            " (a td, th or caption element) that holds one cell of a table block's text. Its"
            " value is three numbers parted by commas: the block's number, then the row and"
            " the cell within the row, counted from 0 as the block's text gives them when it is"
            " split at its row separator and each row at its cell separator. A cell of the"
            " block's text that says nothing has no element. A marked cell's content may be"
            " replaced by the translation of that cell of the block's text; it holds no"
            " picture, control, formula, image map or stylesheet, and no words for a browser"
            " without scripts. The translation of a table block is one text, which is split at"
            " the block's own row and cell separators into the cells that the marks name. The"
            " table itself carries no mark: a table block is scrolled to by its first marked"
            " cell."
        )
    )
    placed: list[BlockNumber] = Field(
        description=(
            "The numbers of the blocks that the page shows in elements of their own: for a"
            " block that is not a table, the element that carries the block attribute; for a"
            " table, every cell of its text that says something, each in an element that"
            " carries the cell attribute. A block not listed has no element of its own in the"
            " page; a figure never has, since the words that describe a picture are not shown"
            " in a page."
        )
    )


class ItemRevisions(BaseModel):
    # The revisions of an item's source, oldest first, and the number of the one that holds
    # the document the item shows now, which is the latest reading and may be a document read
    # before.
    current: RevisionNumber
    revisions: list[Revision]


class HighlightView(BaseModel):
    # A passage a reader marked in an item's source, with what the reader noted on it. The
    # passage is as it was marked, in the revision of that number; the standing says where it
    # lies in the document the item holds now, or that this document does not hold it.
    id: str
    item: str
    revision: RevisionNumber
    passage: Passage
    standing: Standing
    comment: str
    made: AwareDatetime


class ItemHighlights(BaseModel):
    # The highlights of one item, with what the item is called.
    item: str
    title: str
    highlights: list[HighlightView]


class FoundItemView(Tagged):
    # An item that a search found: what it is read as, its title with the words of the query
    # marked in it, where it came from, when it was added, and the passage that holds the words
    # best, none where its title alone holds them all.
    kind: Literal[Holder.ITEM] = Holder.ITEM
    id: str
    media: Media | None
    title: MarkedText
    origin: Origin
    added: AwareDatetime
    passage: FoundPassage | None


class FindingsView(BaseModel):
    # A page of what a search found, best first, with how many items and notes it found in all,
    # whether more follow the page, and whether a part of the library is not searched yet, as
    # one kept before there was a search is not while its index is built.
    building: bool
    items: int
    notes: int
    found: list[Annotated[FoundItemView | FoundNote, Field(discriminator="kind")]]
    more: bool


class NoteEntry(BaseModel):
    # A note as a list of notes shows it: what it is called, how its Markdown begins, when it
    # was first written and last changed, when it was pinned, and the items its passages lie in.
    id: str
    title: str
    opening: str = Field(
        max_length=OPENING_CHARACTERS,
        description=(
            f"The first {OPENING_CHARACTERS} characters of the note's Markdown, or all of it where"
            " it is shorter, cut wherever that falls."
        ),
    )
    made: AwareDatetime
    changed: AwareDatetime
    pinned: PinTime
    items: list[str]


class LinkedPassage(BaseModel):
    # A passage a note links to, under the id the note's Markdown names it by: the item it
    # lies in and what that item is called now, the passage as it was linked, in the revision
    # of that number, and where it stands in the document the item holds now.
    id: str
    item: str
    title: str
    revision: RevisionNumber
    passage: Passage
    standing: Standing


class NoteView(BaseModel):
    # The edition is that of the draft the note holds.
    id: str
    edition: Edition
    title: str
    markdown: str
    passages: list[LinkedPassage]
    deleted: list[PassageId] = Field(
        description=(
            "The ids of passages the note's Markdown linked to whose items were deleted for good"
            " since: the note keeps its text, and the links no longer lead anywhere."
        )
    )
    made: AwareDatetime
    changed: AwareDatetime
    pinned: PinTime


class SubscriptionView(BaseModel):
    # A subscription: the address its reader gave and the feed that address led to, what the
    # feed calls itself and the site it says it belongs to, how it follows the feed, and how
    # its latest poll stands. The postings are how many it lists; the unseen, how many items
    # its postings stand for that a subscription brought, whichever it was, that are read and
    # that the reader has not seen.
    id: str
    address: str
    feed: str
    title: str
    site: str | None
    added: AwareDatetime
    follows: Follows
    resumes: Annotated[
        Way | None,
        Field(
            description=(
                "The way a paused subscription resumes with: the way it had when it was paused,"
                " or the one chosen since; listing what is new where it was paused before ways"
                " were kept. None while it is not paused."
            )
        ),
    ]
    poll: Poll
    page: PageRule | None = Field(default=None, exclude_if=lambda rule: rule is None)
    postings: int
    unseen: int
    folder: str | None


class FolderView(BaseModel):
    # A folder of the sidebar, which holds subscriptions and items.
    id: str
    name: FolderName
    added: AwareDatetime


class AdmittedItem(Tagged):
    # The posting was handed to the library as this item, whose reading says the rest.
    kind: Literal[AdmissionKind.ADMITTED] = AdmissionKind.ADMITTED
    item: ItemEntry


class PostingView(BaseModel):
    # A posting a subscription lists, and what has come of admitting it to the library.
    number: PostingNumber
    title: str
    address: str
    published: AwareDatetime | date | None
    admission: Annotated[Unadmitted | Awaited | AdmittedItem | Deleted, Field(discriminator="kind")]


def refusal(status: HTTPStatus, detail: str) -> Response:
    return Response(
        content=Failure(detail=detail).model_dump_json(), status_code=status, media_type=JSON
    )


def explained(status: HTTPStatus) -> Callable[[Request, Exception], Response]:
    def explain(request: Request, error: Exception) -> Response:
        return refusal(status, error_text(error))

    return explain


def failed(status: HTTPStatus) -> Callable[[Request, Exception], Response]:
    # A failure of what infonium relies on, a model, a feed's site or RSSHub, told as the reader
    # whose request it is may be told it.
    def tell(request: Request, error: Exception) -> Response:
        return refusal(status, told_reason(error, request.state.owner))

    return tell


app.add_exception_handler(NotInLibrary, explained(HTTPStatus.NOT_FOUND))
app.add_exception_handler(PassRefused, explained(HTTPStatus.FORBIDDEN))
app.add_exception_handler(NamelessUpload, explained(HTTPStatus.BAD_REQUEST))
app.add_exception_handler(openai.OpenAIError, failed(HTTPStatus.BAD_GATEWAY))
app.add_exception_handler(UnstructuredCompletion, failed(HTTPStatus.BAD_GATEWAY))
app.add_exception_handler(UnmeteredCompletion, failed(HTTPStatus.BAD_GATEWAY))
app.add_exception_handler(ConversationBusy, explained(HTTPStatus.CONFLICT))
app.add_exception_handler(UnusableTranslation, failed(HTTPStatus.BAD_GATEWAY))
app.add_exception_handler(TranslationNotAsked, explained(HTTPStatus.CONFLICT))
app.add_exception_handler(PassageNotHeld, explained(HTTPStatus.CONFLICT))
app.add_exception_handler(NothingToReadAgain, explained(HTTPStatus.CONFLICT))
app.add_exception_handler(StaleDraft, explained(HTTPStatus.PRECONDITION_FAILED))
app.add_exception_handler(UnreachableModel, failed(HTTPStatus.SERVICE_UNAVAILABLE))
app.add_exception_handler(UnreadableFeed, failed(HTTPStatus.BAD_REQUEST))
app.add_exception_handler(ScheduleStopped, explained(HTTPStatus.SERVICE_UNAVAILABLE))
app.add_exception_handler(FolderNameTaken, explained(HTTPStatus.CONFLICT))
app.add_exception_handler(FollowsSubscription, explained(HTTPStatus.CONFLICT))
app.add_exception_handler(ItemInTrash, explained(HTTPStatus.CONFLICT))
app.add_exception_handler(NotInTrash, explained(HTTPStatus.CONFLICT))
app.add_exception_handler(TrashedAgain, explained(HTTPStatus.PRECONDITION_FAILED))
app.add_exception_handler(ReadingUnderway, explained(HTTPStatus.CONFLICT))
app.add_exception_handler(FindingFailed, explained(HTTPStatus.SERVICE_UNAVAILABLE))


def told_problem(problem: dict[str, Any], owner: str | None) -> dict[str, Any]:
    # A value refused, as the reader of an owner is told of it, without the value: a model
    # chosen that infonium cannot reach for want of GLM's key is a failure of what infonium
    # relies on.
    told = {name: said for name, said in problem.items() if name != VALUE_REFUSED}
    if problem["type"] != UNREACHABLE_MODEL:
        return told
    away = UnreachableModel(problem["msg"], MODEL_AWAY.format(model=problem[VALUE_REFUSED]))
    return told | {"msg": told_reason(away, owner)}


def finite(value: Any) -> Any:
    # A value as JSON holds it, a number that is not finite written as text.
    match value:
        case float() if math.isnan(value):
            return NOT_A_NUMBER
        case float() if math.isinf(value):
            return INFINITY if value > 0 else NEGATIVE_INFINITY
        case dict():
            return {name: finite(held) for name, held in value.items()}
        case list():
            return [finite(held) for held in value]
        case _:
            return value


@app.exception_handler(RequestValidationError)
def refused_values(request: Request, refused: RequestValidationError) -> Response:
    # The answer FastAPI gives itself, with each problem told as the reader may be told of it,
    # without the value refused. A lone surrogate given cannot be written in UTF-8, and failed
    # that answer with 500, so it alone is written as Python's backslashreplace writes it, which
    # inside a JSON string is JSON's escape of it.
    problems = [told_problem(problem, request.state.owner) for problem in refused.errors()]
    written = json.dumps(
        {"detail": finite(jsonable_encoder(problems))},
        ensure_ascii=False,
        separators=COMPACT,
        allow_nan=False,
    )
    return Response(
        content=written.encode(WRITTEN_AS, UNWRITABLE_ESCAPED),
        status_code=HTTPStatus.UNPROCESSABLE_ENTITY,
        media_type=JSON,
    )


# The status each refusal of an operation on accounts is answered with.
REFUSAL_STATUS = {
    RefusalKind.ACCOUNTS_OFF: HTTPStatus.FORBIDDEN,
    RefusalKind.NOT_SIGNED_IN: HTTPStatus.UNAUTHORIZED,
    RefusalKind.WRONG_DETAILS: HTTPStatus.UNAUTHORIZED,
    RefusalKind.TOO_MANY_ATTEMPTS: HTTPStatus.TOO_MANY_REQUESTS,
    RefusalKind.INVITE_UNKNOWN: HTTPStatus.FORBIDDEN,
    RefusalKind.INVITE_USED: HTTPStatus.FORBIDDEN,
    RefusalKind.INVITE_EXPIRED: HTTPStatus.FORBIDDEN,
    RefusalKind.INVITE_REVOKED: HTTPStatus.FORBIDDEN,
    RefusalKind.INVITE_NOT_OPEN: HTTPStatus.CONFLICT,
    RefusalKind.NAME_TAKEN: HTTPStatus.CONFLICT,
    RefusalKind.NAME_NOT_ALLOWED: HTTPStatus.BAD_REQUEST,
    RefusalKind.PASSWORD_TOO_SHORT: HTTPStatus.BAD_REQUEST,
    RefusalKind.PASSWORD_TOO_LONG: HTTPStatus.BAD_REQUEST,
    RefusalKind.WRONG_PASSWORD: HTTPStatus.FORBIDDEN,
    RefusalKind.NOT_ADMIN: HTTPStatus.FORBIDDEN,
}


def account_refusal(kind: RefusalKind, reason: str) -> Response:
    return Response(
        content=AccountRefusal(detail=reason, kind=kind).model_dump_json(),
        status_code=REFUSAL_STATUS[kind],
        media_type=JSON,
    )


@app.exception_handler(AccountRefused)
def refused_account(request: Request, refused: AccountRefused) -> Response:
    return account_refusal(refused.kind, error_text(refused))


@app.exception_handler(HeldBack)
def held_back(request: Request, held: HeldBack) -> Response:
    # A refusal for too many failed attempts says when they may be made again.
    refused = account_refusal(held.kind, error_text(held))
    refused.headers[RETRY_AFTER] = str(held.seconds)
    return refused


NOT_IN_LIBRARY: dict[int | str, dict[str, Any]] = {HTTPStatus.NOT_FOUND: {"model": Failure}}
NAMELESS: dict[int | str, dict[str, Any]] = {HTTPStatus.BAD_REQUEST: {"model": Failure}}
PASS_REFUSED: dict[int | str, dict[str, Any]] = {HTTPStatus.FORBIDDEN: {"model": Failure}}
SERVED_PAGE: dict[int | str, dict[str, Any]] = {
    HTTPStatus.OK: {"content": {HTML_MEDIA_TYPE: {"schema": {"type": "string"}}}}
}
UPSTREAM_FAILED: dict[int | str, dict[str, Any]] = {HTTPStatus.BAD_GATEWAY: {"model": Failure}}
UNREACHABLE: dict[int | str, dict[str, Any]] = {HTTPStatus.SERVICE_UNAVAILABLE: {"model": Failure}}
ANSWERING: dict[int | str, dict[str, Any]] = {HTTPStatus.CONFLICT: {"model": Failure}}
NOT_ASKED: dict[int | str, dict[str, Any]] = {HTTPStatus.CONFLICT: {"model": Failure}}
# A passage that its own document does not hold as it was given: a block it names is not
# there, or the words at a range are not its quote.
NOT_HELD: dict[int | str, dict[str, Any]] = {HTTPStatus.CONFLICT: {"model": Failure}}
# An upload whose reading never succeeded, of which nothing is kept to read again.
NOTHING_KEPT: dict[int | str, dict[str, Any]] = {HTTPStatus.CONFLICT: {"model": Failure}}
# A note has a later writing than the one a draft was written from, or an item has been
# restored and moved to the trash again since the question asking to delete it.
STALE: dict[int | str, dict[str, Any]] = {HTTPStatus.PRECONDITION_FAILED: {"model": Failure}}
# An address that cannot be subscribed to: it leads to no feed, or its feed cannot be read.
NO_FEED: dict[int | str, dict[str, Any]] = {HTTPStatus.BAD_REQUEST: {"model": Failure}}
# The schedule of subscriptions stopped on a fault, until infonium starts again: what every
# operation on subscriptions may be answered.
SCHEDULE_STOPPED: dict[int | str, dict[str, Any]] = {
    HTTPStatus.SERVICE_UNAVAILABLE: {"model": Failure}
}
# Another folder of the owner's has the name asked for.
NAME_TAKEN: dict[int | str, dict[str, Any]] = {HTTPStatus.CONFLICT: {"model": Failure}}
# An item named follows its subscription, and so is placed only with it.
FOLLOWING: dict[int | str, dict[str, Any]] = {HTTPStatus.CONFLICT: {"model": Failure}}
# An item in the trash takes no mark until it is restored.
IN_TRASH: dict[int | str, dict[str, Any]] = {HTTPStatus.CONFLICT: {"model": Failure}}
# An item is deleted for good only from the trash, and not while it is being read or a question
# about it or the library is being answered.
NOT_DELETABLE: dict[int | str, dict[str, Any]] = {HTTPStatus.CONFLICT: {"model": Failure}}
# How many postings a list of them holds unless more or fewer are asked for, and at most.
POSTINGS_LISTED = 50
MOST_POSTINGS_LISTED = 200
# What a model's failure to answer is told as, once the lines of an answer have begun.


def session_cookie(request: Request) -> str:
    # The name of the cookie that carries a session over the request's scheme: over HTTPS the one
    # that only the app's own host can have set, and the other is not read there.
    return SECURE_SESSION_COOKIE if request.url.scheme == HTTPS else SESSION_COOKIE


def give_session(response: Response, request: Request, token: str) -> None:
    # The cookie that carries the session, which lasts as long as the session does unused.
    response.set_cookie(
        session_cookie(request),
        token,
        max_age=int(SESSION_LASTS.total_seconds()),
        path=COOKIE_PATH,
        secure=request.url.scheme == HTTPS,
        httponly=True,
        samesite=COOKIE_SITES,
    )


def forget_session(response: Response, request: Request) -> None:
    # The cookie of a session that has ended is cleared, and the browser forgets the answers it
    # keeps, which may be the account's.
    response.delete_cookie(
        session_cookie(request),
        path=COOKIE_PATH,
        secure=request.url.scheme == HTTPS,
        httponly=True,
        samesite=COOKIE_SITES,
    )
    response.headers[CLEAR_SITE_DATA] = KEPT_ANSWERS


def asks_for_a_page(request: Request) -> bool:
    # By the path the router matches a route by: a server given a root path, as uvicorn's
    # --root-path, puts it before the path, and the router takes it off again.
    path = get_route_path(request.scope)
    return request.method in PAGE_METHODS and PAGE_ROUTE.fullmatch(path) is not None


def needs_session(request: Request) -> bool:
    # A page is opened by its pass alone (item_page).
    path = get_route_path(request.scope)
    return (
        path.startswith(API_PREFIX)
        and (request.method, path) not in OPEN_REQUESTS
        and not asks_for_a_page(request)
    )


async def found_session(request: Request) -> FoundSession | None:
    # The session the request's cookie carries, if it carries one that lasts. Finding it may
    # write down its use, which waits for any other writer, so it is done beside the loop that
    # serves the requests.
    token = request.cookies.get(session_cookie(request))
    if token is None:
        return None
    return await run_in_threadpool(account_store().session, token, datetime.now(UTC))


# The gate is added before refuse_other_sites, which so stands in front of it.
@app.middleware("http")
async def session_gate(
    request: Request, answered: Callable[[Request], Awaitable[Response]]
) -> Response:
    # The one place that knows whose a request is, which every request passes, whatever route
    # it is for. Accounts off, every request is the owner local's. On, a request is the owner's
    # whose session its cookie carries; one that needs a session and carries none that lasts is
    # refused, and the cookie of an ended one cleared. The cookie of a session whose use is
    # written down now is given again, unless the answer gives or clears it itself.
    path = get_route_path(request.scope)
    device_request = (request.method, path) in DEVICE_REQUESTS
    connector_scope = plugin_auth.resource_scope(request.method, path)
    if device_request or connector_scope is not None:
        request.state.owner = None
        if not settings.accounts:
            return account_refusal(RefusalKind.ACCOUNTS_OFF, ACCOUNTS_ARE_OFF)
        # A connector never reads or refreshes a reader session, even if a cookie accompanies
        # its request. Each resource route requires plugin_access for its registered scope.
        if connector_scope is not None:
            try:
                await run_in_threadpool(plugin_auth.authenticated_grant, request, connector_scope)
            except HTTPException as invalid_grant:
                response = await http_exception_handler(request, invalid_grant)
                response.headers["Cache-Control"] = "no-store"
                return response
        response = await answered(request)
        response.headers["Cache-Control"] = "no-store"
        return response
    authorization = request.headers.get("Authorization", "")
    if path.startswith(API_PREFIX) and authorization.partition(" ")[0].casefold() == "bearer":
        return refusal(HTTPStatus.UNAUTHORIZED, "reader_session_required")
    if not settings.accounts:
        request.state.owner = LOCAL_OWNER
        return await answered(request)
    found = await found_session(request)
    request.state.owner = None if found is None else found.owner
    page_account = request.headers.get(PAGE_ACCOUNT)
    if found is not None and page_account not in (None, found.owner) and needs_session(request):
        # A page left open for an account whose cookie carries another's session now: refused as
        # one whose session ended, so that it writes nothing to the other account's library, and
        # loads again for the account signed in. The cookie is the other account's, and stays.
        response = account_refusal(RefusalKind.NOT_SIGNED_IN, ANOTHER_ACCOUNT)
    elif found is None and needs_session(request):
        refused = account_refusal(RefusalKind.NOT_SIGNED_IN, NO_SESSION)
        if session_cookie(request) in request.cookies:
            forget_session(refused, request)
        return refused
    else:
        response = await answered(request)
    if found is not None and found.renewed and SET_COOKIE not in response.headers:
        give_session(response, request, found.token)
    return response


@app.middleware("http")
async def refuse_other_sites(
    request: Request, answered: Callable[[Request], Awaitable[Response]]
) -> Response:
    # A page of another site may not change the library: a form posted across sites needs
    # no leave from this service. A browser says which site a request comes from; where it
    # does not, which it does not over plain HTTP to a named host, the origin it names must
    # be this host. A client that is no browser names neither and is let through.
    # Nor may such a page ask anything else of infonium, where its browser says so, but by a
    # link followed or a frame opened here, or for a kept page: Safari sends the reader's cookie
    # with a picture or a stylesheet that a kept page of this site asks for. It is refused before
    # the gate, so that it renews no session.
    site = request.headers.get(FETCH_SITE)
    origin = request.headers.get(ORIGIN)
    path = get_route_path(request.scope)
    # The credential exchange and the reader's consent must also agree on the scheme.
    if (
        path.startswith(("/api/account/plugins/", "/api/plugins/v1/"))
        and origin is not None
        and origin != f"{request.url.scheme}://{request.headers.get(HOST)}"
    ):
        return refusal(HTTPStatus.FORBIDDEN, OTHER_SITE)
    if site is not None:
        foreign = site not in OWN_SITES
    else:
        foreign = origin is not None and not of_host(origin, request.headers.get(HOST))
    if foreign and request.method not in SAFE_METHODS:
        return refusal(HTTPStatus.FORBIDDEN, OTHER_SITE)
    if site is not None and foreign and not navigated(request) and not asks_for_a_page(request):
        return refusal(HTTPStatus.FORBIDDEN, OTHER_SITE)
    return await answered(request)


def of_host(origin: str, host: str | None) -> bool:
    # Whether an origin names the host, and the port, that a request was sent to; one that cannot
    # be read names none.
    try:
        return urlsplit(origin).netloc == host
    except ValueError:
        return False


def navigated(request: Request) -> bool:
    # A page opened in a tab or a frame, as a link followed is; one put in a plugin's place is
    # no page the reader opened.
    return (
        request.headers.get(FETCH_MODE) == NAVIGATE
        and request.headers.get(FETCH_DEST) not in IN_A_PLUGINS_PLACE
    )


# Added last, so that it stands in front of every other part of the service.
@app.middleware("http")
async def page_host_alone(
    request: Request, answered: Callable[[Request], Awaitable[Response]]
) -> Response:
    # Where a host of its own serves kept pages, it answers nothing but a page, and no other host
    # answers one: another site's page, which has an origin of its own there, stands on no host
    # that knows a session, an account or the app. The host is told by its name alone, however
    # a request spells it, since a browser keeps cookies by the name and not by the port.
    if settings.page_origin is not None:
        page_host = host_name(urlsplit(settings.page_origin).netloc)
        on_page_host = host_name(request.headers.get(HOST, "")) == page_host
        if on_page_host != asks_for_a_page(request):
            return refusal(HTTPStatus.NOT_FOUND, NOT_HERE)
    return await answered(request)


def host_name(host: str) -> str | None:
    # The name a Host header gives, in lower case, without its port and without the one trailing
    # dot that names the same host; none where the header gives no name.
    try:
        name = urlsplit(f"//{host}").hostname
    except ValueError:
        return None
    return (name or "").removesuffix(".") or None


def current_owner(request: Request) -> str:
    # The owner the gate found the request to be of, which a request that needs a session has.
    owner: str | None = request.state.owner
    if owner is None:
        raise AccountRefused(RefusalKind.NOT_SIGNED_IN, NO_SESSION)
    return owner


Owner = Annotated[str, Depends(current_owner)]


def owner_preferences(owner: Owner) -> Preferences:
    with library_store().read_transaction(owner) as transaction:
        chosen = PreferenceShelf(transaction).chosen()
    return applied(chosen, preference_defaults())


OwnerPreferences = Annotated[Preferences, Depends(owner_preferences)]


def translating_with(model: str | None, preferences: Preferences) -> str:
    return preferences.translation_model if model is None else model


def answering_with(model: str | None, preferences: Preferences) -> str:
    return preferences.answering_model if model is None else model


def questioned_item(item_id: str, owner: Owner) -> Iterator[Questioned]:
    # The item's conversation, held for a question until the question's response has been
    # sent, with what the question is asked of. A conversation that is answering, or an item
    # without a document, is refused before a line of the answer is sent.
    with answering().claimed(ItemConversation(owner=owner, item_id=item_id), ITEM_BUSY):
        with library_store().transaction(owner) as transaction:
            questioned = Questioned(
                holding=Library(transaction).holding(item_id),
                turns=item_turns(transaction, item_id).turns(),
            )
        yield questioned


QuestionedItem = Annotated[Questioned, Depends(questioned_item)]


async def ended_on_leaving(request: Request, end: Callable[[], None]) -> None:
    # The server says the connection is gone also once the response is complete, when ending
    # what answers ends nothing.
    while (await request.receive())[MESSAGE_TYPE] != DISCONNECT:
        pass
    end()


def chosen_answerer(preferences: OwnerPreferences, model: ChosenModel = None) -> LanguageModel:
    # The model that answers a question, made before a line of the answer is sent, so that
    # one that cannot be reached is refused as the request.
    name = answering_with(model, preferences)
    answerer = answering_model(name)
    effort = preferences.chat_efforts.get(name, settings.default_chat_effort(name))
    return answerer.with_effort(effort)


Answerer = Annotated[LanguageModel, Depends(chosen_answerer)]


async def answer_ending(request: Request) -> AsyncIterator[Ending]:
    # A reader who leaves in the middle of an answer ends it at once, whatever the model is
    # doing: the thread that writes the lines waits in a read of the model's reply, and only
    # cutting the reply's connection ends that wait.
    ending = Ending()
    watching = asyncio.create_task(ended_on_leaving(request, ending.end))
    try:
        yield ending
    finally:
        watching.cancel()


AnswerEnding = Annotated[Ending, Depends(answer_ending)]


async def look_given_up(request: Request) -> AsyncIterator[Event]:
    # A look whose asker has left, as the add panel does when it is closed or asks of another
    # address, is given up at once: the programs it waits on are ended, and its own fetch reads
    # no further.
    given_up = Event()
    watching = asyncio.create_task(ended_on_leaving(request, given_up.set))
    try:
        yield given_up
    finally:
        watching.cancel()


LookGivenUp = Annotated[Event, Depends(look_given_up)]


def entry_of(seen: SeenItem, placed: Placed, marked: Marked) -> ItemEntry:
    item = seen.item
    return ItemEntry(
        id=item.id,
        origin=item.origin,
        reading=item.reading,
        seen=seen.seen,
        media=media_of(seen.media_type),
        folder=placed.item_folder(item),
        mark=marked.marks.get(item.id),
        trash=marked.trash.get(item.id),
    )


def answered_entry(owner: str, item: Item) -> ItemEntry:
    # The entry of an item as an operation left it, with when it was seen, where it is and how
    # it is marked.
    with library_store().read_transaction(owner) as transaction:
        seen = Library(transaction).seen_as(item)
        placed = Folders(transaction).placed()
        marked = Marks(transaction).marked()
    return entry_of(seen, placed, marked)


def entry_now(transaction: OwnerTransaction, item_id: str) -> ItemEntry:
    # The entry of an item as the transaction finds it.
    library = Library(transaction)
    seen = library.seen_as(library.item(item_id))
    return entry_of(seen, Folders(transaction).placed(), Marks(transaction).marked())


def placed_now(owner: str) -> Placed:
    # Where the owner's subscriptions and items are, for what an operation of the poller left
    # in a transaction of its own.
    with library_store().read_transaction(owner) as transaction:
        return Folders(transaction).placed()


def marked_now(owner: str) -> Marked:
    # How the owner's items are marked, and which are in the trash, for what an operation of the
    # poller left in a transaction of its own.
    with library_store().read_transaction(owner) as transaction:
        return Marks(transaction).marked()


def subscription_view(counted: CountedSubscription, placed: Placed) -> SubscriptionView:
    subscription = counted.subscription
    return SubscriptionView(
        id=subscription.id,
        address=subscription.address,
        feed=subscription.feed,
        title=subscription.title,
        site=subscription.site,
        added=subscription.added,
        follows=subscription.follows,
        resumes=counted.resumes,
        poll=subscription.poll,
        page=subscription.page,
        postings=counted.postings,
        unseen=counted.unseen,
        # A subscription removed since the placements were read has no placement either.
        folder=placed.subscriptions.get(subscription.id),
    )


def posting_view(shown: ShownPosting, placed: Placed, marked: Marked) -> PostingView:
    match shown.admission:
        case HeldItem(item=item):
            admission: Unadmitted | Awaited | AdmittedItem | Deleted = AdmittedItem(
                item=entry_of(item, placed, marked)
            )
        case Unadmitted() | Awaited() | Deleted() as unheld:
            admission = unheld
    posting = shown.posting
    return PostingView(
        number=shown.number,
        title=posting.title,
        address=posting.address,
        published=posting.published,
        admission=admission,
    )


def language_view(language: ReadingLanguage) -> LanguageView:
    return LanguageView(
        name=language.name, tag=language.tag, interface_names=language.interface_names
    )


def translation_view(standing: TranslationStanding) -> TranslationView:
    return TranslationView(
        document=standing.document,
        language=language_view(standing.language),
        progress=standing.progress,
        input_tokens=standing.input_tokens,
        output_tokens=standing.output_tokens,
        blocks=standing.blocks,
        blocks_to_translate=standing.blocks_to_translate,
    )


def compose_digest(
    holding: Holding,
    chosen: ChosenStyle,
    model: LanguageModel,
    language: ReadingLanguage,
) -> Digest:
    # Written in the reading language given, which the digest keeps whatever the owner reads
    # in later.
    completion = digest_for_blocks(
        holding.title,
        holding.document,
        digest_instructions(language, chosen),
        lambda instructions, prompt: model.structured(instructions, prompt, DraftDigest),
    )
    return Digest(
        document_id=holding.document.id,
        chosen=chosen,
        model=model.name,
        written=datetime.now(UTC),
        input_tokens=completion.input_tokens,
        output_tokens=completion.output_tokens,
        sections=grounded_sections(holding.document, completion.output),
    )


def written_digest(
    holding: Holding,
    owner: str,
    chosen: ChosenStyle,
    model: LanguageModel,
    language: ReadingLanguage,
) -> Digest:
    digest = compose_digest(holding, chosen, model, language)
    if chosen.style is DigestStyle.FLASH:
        with library_store().write_transaction(owner) as transaction:
            Marks(transaction).untrashed(holding.document.item_id)
            Library(transaction).keep_digest(digest)
            flash_written(transaction, holding.document)
    else:
        with library_store().library(owner) as library:
            library.keep_digest(digest)
    return digest


@app.get("/api/items")
def list_items(owner: Owner) -> list[ItemEntry]:
    # Every item of the library but those in the trash, the one added last first.
    with library_store().read_transaction(owner) as transaction:
        listed = Library(transaction).seen_items()
        placed = Folders(transaction).placed()
        marked = Marks(transaction).marked()
    return [entry_of(seen, placed, marked) for seen in listed if seen.item.id not in marked.trash]


def restored(owner: str, item: Item) -> Item:
    # An item its reader adds again comes out of the trash, as it was when it was moved there.
    with library_store().write_transaction(owner) as transaction:
        marks = Marks(transaction)
        was_trashed = marks.is_trashed(item.id)
        marks.restore(item.id)
    if was_trashed:
        flash_queue().wake()
    return item


@app.post("/api/items")
def import_link(link: LinkImport, owner: Owner) -> ItemEntry:
    # A fragment names a place in a page, not another page. An item in the trash that the link
    # leads to is restored, and read again.
    item = intake().begin_address(owner, link.origin())
    return answered_entry(owner, restored(owner, item))


@app.post("/api/look")
def look_at(asked: LookAsked, owner: Owner, given_up: LookGivenUp, response: Response) -> Look:
    # What an address is, told as reading or subscribing to it would tell it: a web page, a PDF,
    # a recording, a feed that can be followed, or nothing that infonium reads, and why. Nothing
    # is kept of it, by the service or by the browser; a look whose asker leaves is given up.
    # A look asks nothing of the library, but it is asked as a change is, so that a page of
    # another site cannot make the service look at addresses.
    response.headers[CACHING] = NOT_KEPT
    return looker().look(owner, asked.address, given_up)


@app.post("/api/look/following")
def look_at_following(
    asked: LookAsked, owner: Owner, given_up: LookGivenUp, response: Response
) -> FollowingLook:
    # The feed that subscribing to an address would subscribe to: for a web page, that of its
    # site, where the site keeps one; for a recording, its list, show or channel. Nothing is
    # kept of it.
    response.headers[CACHING] = NOT_KEPT
    return looker().following(owner, asked.address, given_up)


@app.post("/api/look/page", responses=NO_FEED)
def look_at_page(
    asked: PageLookAsked, owner: Owner, given_up: LookGivenUp, response: Response
) -> PageLook:
    response.headers[CACHING] = NOT_KEPT
    return looker().page(
        owner, asked.address, asked.rule, asked.dynamic, settings.browser, given_up
    )


@app.post("/api/items/upload", responses=NAMELESS)
def import_upload(file: UploadFile, owner: Owner) -> ItemEntry:
    if file.filename is None:
        raise TypeError("a file sent in a form has a name")
    name = PurePath(file.filename).name
    if not name:
        raise NamelessUpload(NAMELESS_UPLOAD)
    item = intake().begin_upload(owner, name, library_store().staged(file.file))
    return answered_entry(owner, restored(owner, item))


@app.get("/api/items/{item_id}", responses=NOT_IN_LIBRARY)
def item_entry(item_id: str, owner: Owner) -> ItemEntry:
    # The item, in the trash or not.
    with library_store().read_transaction(owner) as transaction:
        return entry_now(transaction, item_id)


@app.put("/api/items/{item_id}/seen", responses=NOT_IN_LIBRARY)
def see_item(item_id: str, owner: Owner) -> ItemEntry:
    # The reader has the item's document on show. The first time is kept as when the item was
    # seen; a later one changes nothing.
    with library_store().write_transaction(owner) as transaction:
        seen = Library(transaction).see(item_id, datetime.now(UTC))
        placed = Folders(transaction).placed()
        marked = Marks(transaction).marked()
    return entry_of(seen, placed, marked)


@app.put("/api/items/{item_id}/mark", responses=NOT_IN_LIBRARY | IN_TRASH)
def mark_item(item_id: str, choice: MarkChoice, owner: Owner) -> MarkedEntry:
    # Gives the item the mark chosen in place of the one it has, and takes it for seen; or
    # clears its mark, which leaves it as seen as it was. Marking it as it is marked already
    # keeps when it was marked. An item in the trash is refused.
    with library_store().write_transaction(owner) as transaction:
        before = Marks(transaction).mark(item_id, choice.mark, datetime.now(UTC))
        return MarkedEntry(entry=entry_now(transaction, item_id), before=before)


@app.put("/api/items/{item_id}/marking", responses=NOT_IN_LIBRARY | IN_TRASH)
def put_back_marking(item_id: str, before: Marking, owner: Owner) -> ItemEntry:
    # Puts the item's mark and when it was seen back as they were before an operation that the
    # reader takes back, exactly as given. An item in the trash is refused.
    with library_store().write_transaction(owner) as transaction:
        Marks(transaction).put_back(item_id, before)
        return entry_now(transaction, item_id)


@app.put("/api/items/{item_id}/trash", responses=NOT_IN_LIBRARY)
def trash_item(item_id: str, owner: Owner) -> ItemEntry:
    # Moves the item to the trash, and takes it for seen: it leaves every list but the trash's,
    # with its mark and its folders kept for its restoring. An item in the trash already stays
    # as it was moved there.
    with library_store().write_transaction(owner) as transaction:
        Marks(transaction).trash(item_id, datetime.now(UTC))
        return entry_now(transaction, item_id)


@app.delete("/api/items/{item_id}/trash", responses=NOT_IN_LIBRARY)
def restore_item(item_id: str, owner: Owner) -> ItemEntry:
    # Takes the item out of the trash as it was when it was moved there: with its mark, in its
    # folders, and unseen again if it was unseen then. An item not in the trash stays as it is.
    with library_store().write_transaction(owner) as transaction:
        Marks(transaction).restore(item_id)
        entry = entry_now(transaction, item_id)
    flash_queue().wake()
    return entry


@app.delete(
    "/api/items/{item_id}",
    responses=NOT_IN_LIBRARY | NOT_DELETABLE | STALE,
    status_code=HTTPStatus.NO_CONTENT,
)
def delete_item(item_id: str, owner: Owner, trashed: AwareDatetime | None = None) -> None:
    # Deletes an item in the trash for good, with everything the library keeps of it: its
    # documents and their files, digests, translations, highlights, its conversation and its
    # rows in the index. Notes that cite it keep their text; their citations of it say it was
    # deleted. An item not in the trash is refused, and so is one that is being read, or while a
    # question about it or the library is being answered. Given when it was moved there, a
    # later visit to the trash needs another confirmation.
    deletion().delete(owner, item_id, trashed)


@app.get("/api/trash")
def list_trash(owner: Owner) -> list[ItemEntry]:
    # The items in the trash, the one moved there last first, each saying when the service
    # deletes it for good.
    with library_store().read_transaction(owner) as transaction:
        listed = Library(transaction).seen_items()
        placed = Folders(transaction).placed()
        marked = Marks(transaction).marked()
    held = {seen.item.id: seen for seen in listed if seen.item.id in marked.trash}
    newest = sorted(held, key=lambda item_id: marked.trash[item_id].trashed, reverse=True)
    return [entry_of(held[item_id], placed, marked) for item_id in newest]


@app.post("/api/trash/deletions")
def delete_from_trash(named: TrashDeletion, owner: Owner) -> list[ItemEntry]:
    # Deletes for good each item named that is in the trash, as deleting each one does; one that
    # is being read, about which a question is being answered, or that is no longer in the trash
    # stays, and an item not named, as one moved to the trash after the question was asked, is
    # left alone. The items named that the library still holds, as they are now.
    deletion().delete_each(owner, named.items)
    with library_store().read_transaction(owner) as transaction:
        listed = Library(transaction).seen_items()
        placed = Folders(transaction).placed()
        marked = Marks(transaction).marked()
    held = set(named.items)
    return [entry_of(seen, placed, marked) for seen in listed if seen.item.id in held]


@app.get("/api/marked/{mark}")
def list_marked(mark: MarkKind, owner: Owner) -> list[ItemEntry]:
    # The items of the mark given, but those in the trash, the one marked last first.
    with library_store().read_transaction(owner) as transaction:
        listed = Library(transaction).seen_items()
        placed = Folders(transaction).placed()
        marked = Marks(transaction).marked()
    held = {
        seen.item.id: seen
        for seen in listed
        if seen.item.id not in marked.trash
        and seen.item.id in marked.marks
        and marked.marks[seen.item.id].kind == mark
    }
    newest = sorted(held, key=lambda item_id: marked.marks[item_id].marked, reverse=True)
    return [entry_of(held[item_id], placed, marked) for item_id in newest]


@app.get("/api/items/{item_id}/citing", responses=NOT_IN_LIBRARY)
def citing_notes(item_id: str, owner: Owner) -> list[NoteEntry]:
    # The notes whose passages lie in the item, the one changed last first: those that lose
    # their citations when the item is deleted for good.
    with library_store().read_transaction(owner) as transaction:
        Library(transaction).item(item_id)
        listed = Notes(transaction).citing(item_id)
    return [note_entry(note) for note in listed]


def speakers_view(transaction: OwnerTransaction, document: Document) -> SpeakersView:
    numbers = speaker_numbers(document.blocks)
    return SpeakersView(
        names={id: speaker.name for id, speaker in document.speakers.items()},
        numbers={id: numbers[id] for id, speaker in document.speakers.items() if speaker.numbered},
        awaited=AwaitedNames(transaction).holds(document.id),
    )


def document_view(transaction: OwnerTransaction, document: Document) -> DocumentView:
    return DocumentView(
        archive_url=document.archive_url,
        id=document.id,
        media_type=document.media_type,
        blocks=document.blocks,
        speakers=speakers_view(transaction, document),
    )


@app.get("/api/items/{item_id}/document", responses=NOT_IN_LIBRARY)
def item_document(item_id: str, owner: Owner) -> DocumentView:
    with library_store().read_transaction(owner) as transaction:
        return document_view(transaction, Library(transaction).holding(item_id).document)


@app.get("/api/documents/{document_id}/speakers", responses=NOT_IN_LIBRARY)
def document_speakers(document_id: str, owner: Owner) -> SpeakersView:
    # The speakers of a document of the owner's, any revision of an item, for a reader who waits
    # for their names.
    with library_store().read_transaction(owner) as transaction:
        return speakers_view(transaction, Library(transaction).owned_document(document_id))


@app.patch("/api/documents/{document_id}/speakers/{speaker_id}", responses=NOT_IN_LIBRARY)
def name_speaker(
    document_id: str, speaker_id: SpeakerId, naming: SpeakerNaming, owner: Owner
) -> SpeakersView:
    # The reader names a speaker of the document an item holds. The name stands wherever the
    # speaker is named from now on, and in the documents the item is read into later.
    with library_store().write_transaction(owner) as transaction:
        document = GivenNames(transaction).give(document_id, speaker_id, naming.name)
        return speakers_view(transaction, document)


@app.post("/api/items/{item_id}/reading", responses=NOT_IN_LIBRARY | NOTHING_KEPT)
def read_again(item_id: str, owner: Owner) -> ItemEntry:
    # Starts a new reading of the item's source: a link is fetched again, and an upload is
    # read again from the file the library keeps of it. Where a reading of the item is under
    # way already, that one goes on and no other starts. The document the item holds stays
    # until the new reading has given another. An upload whose reading never succeeded has no
    # file kept to read again, and is refused as a conflict.
    return answered_entry(owner, intake().begin_again(owner, item_id))


@app.get("/api/items/{item_id}/revisions", responses=NOT_IN_LIBRARY)
def item_revisions(item_id: str, owner: Owner) -> ItemRevisions:
    # An item without a document has no revisions.
    with library_store().transaction(owner) as transaction:
        match Library(transaction).item(item_id).reading:
            case Read(document=document_id):
                revisions = Revisions(transaction)
                return ItemRevisions(
                    current=revisions.of_document(document_id).number,
                    revisions=revisions.of_item(item_id),
                )
            case _:
                raise NotInLibrary(f"item {item_id} has no document in the library")


@app.get("/api/items/{item_id}/revisions/{number}/document", responses=NOT_IN_LIBRARY)
def revision_document(item_id: str, number: RevisionNumber, owner: Owner) -> DocumentView:
    # The document of one revision of the item, the one it holds now or an earlier one.
    with library_store().read_transaction(owner) as transaction:
        revision = Revisions(transaction).numbered(item_id, number)
        document = Library(transaction).owned_document(revision.document)
        return document_view(transaction, document)


@app.post("/api/items/{item_id}/standing", responses=NOT_IN_LIBRARY | NOT_HELD)
def passage_standing(item_id: str, passage: Passage, owner: Owner) -> Standing:
    # Where a passage of any revision of the item stands in the document the item holds now.
    # A passage of a document that is no revision of the item is not in the library.
    with library_store().library(owner) as library:
        holding = library.holding(item_id)
        marked_in = library.owned_document(passage.document_id)
    if marked_in.item_id != item_id:
        raise NotInLibrary(f"document {marked_in.id} is no revision of item {item_id}")
    return standing_in(held_passage(passage, marked_in), marked_in, holding.document)


@app.get("/api/items/{item_id}/offline", responses=NOT_IN_LIBRARY, response_class=HTMLResponse)
def download_book(item_id: str, owner: Owner, preferences: OwnerPreferences) -> HTMLResponse:
    store = library_store()
    with store.read_transaction(owner) as transaction:
        book = offline_book(
            store,
            transaction,
            item_id,
            reading_language(preferences.reading_language).name,
            preferences.interface_language == "en",
        )
    return HTMLResponse(
        book,
        headers={
            "Content-Disposition": f'attachment; filename="infonium-{item_id}.html"',
            "Cache-Control": "private, no-store",
        },
    )


class ArchiveCapture(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document: str
    address: str = Field(max_length=8192)


class ArchiveLookup(BaseModel):
    # A missing or mistyped capture address must never start a search and release.
    model_config = ConfigDict(extra="forbid")
    document: str
    lookup: Literal["closest"]


@app.get("/api/items/{item_id}/release", responses=NOT_IN_LIBRARY)
def can_release_source(item_id: str, document: str, owner: Owner) -> bool:
    with library_store().read_transaction(owner) as transaction:
        library = Library(transaction)
        current = library.holding(item_id).document
        if current.id != document or current.archive_url is not None:
            return False
        try:
            releasable_source(library.item(item_id).origin, current)
        except ArchiveRefused:
            return False
        return True


class ReleaseReceipt(BaseModel):
    archive_url: str
    released_bytes: int


@app.post(
    "/api/items/{item_id}/release",
    response_model=ReleaseReceipt,
    responses=NOT_IN_LIBRARY | NOT_HELD | {204: {"description": "Released without a receipt"}},
)
def release_source(
    item_id: str,
    capture: ArchiveCapture | ArchiveLookup,
    owner: Owner,
    preferences: OwnerPreferences,
    receipt: bool = False,
) -> ReleaseReceipt | Response:
    def released(address: str, size: int = 0) -> ReleaseReceipt | Response:
        if receipt:
            return ReleaseReceipt(archive_url=address, released_bytes=size)
        return Response(status_code=HTTPStatus.NO_CONTENT)

    store = library_store()
    with store.read_transaction(owner) as transaction:
        library = Library(transaction)
        item = library.item(item_id)
        document = library.holding(item_id).document
        read = Revisions(transaction).of_document(document.id).read
        release = source_release(owner, document)
        pending = document.archive_url is not None and release_pending(transaction, release)
    if document.id != capture.document:
        return refusal(HTTPStatus.CONFLICT, "The current revision changed.")
    size = 0
    try:
        # Retrying a release always uses the recorded capture, even if the index
        # now lists a different one first.
        address = capture.address if isinstance(capture, ArchiveCapture) else document.archive_url
        if document.archive_url is not None and document.archive_url != address:
            return refusal(HTTPStatus.CONFLICT, "The original already has a verified capture.")
        if document.archive_url is not None and document.verified_snapshot == document.snapshot:
            if not pending:
                return released(document.archive_url)
            address = document.archive_url
        else:
            # A legacy capture might have been checked against a previous file. Verify
            # any remaining bytes, including a file still in use by another item.
            try:
                size = store.snapshot(document.snapshot).stat().st_size
            except FileNotFoundError:
                if document.archive_url is not None:
                    return released(document.archive_url)
                raise
            address = verified_capture(
                item.origin, document, read, size, address, proxy=settings.wayback_proxy
            )
    except OSError:
        return refusal(HTTPStatus.CONFLICT, "The local file could not be checked.")
    except ArchiveRefused as error:
        reason = error.reason
        return refusal(
            HTTPStatus.CONFLICT, reason.en if preferences.interface_language == "en" else reason.zh
        )
    with intake().quiesced():
        with store.write_transaction(owner) as transaction:
            library = Library(transaction)
            # The same URL and bytes can belong to a newly added item. The earlier
            # request to release its original ends with the item it was made for.
            current_item = library.item(item_id)
            current = library.holding(item_id).document
            if (
                current_item.added != item.added
                or current_item.origin != item.origin
                or current.id != document.id
                or current.snapshot != document.snapshot
                or (document.archive_url is not None and current.archive_url is None)
            ):
                return refusal(HTTPStatus.CONFLICT, "The current revision changed.")
            if current.archive_url is not None and current.archive_url != address:
                return refusal(HTTPStatus.CONFLICT, "The original already has a verified capture.")
            if current.archive_url is None or current.verified_snapshot != document.snapshot:
                library.record_release(current, address, verified_snapshot=document.snapshot)
            if current.archive_url is not None or (
                receipt and library.keeps_snapshot(current.snapshot)
            ):
                size = 0
            if not release_pending(transaction, release):
                write_release(transaction, release)
        try:
            deletion().release(release)
        except OSError:
            return refusal(HTTPStatus.CONFLICT, "The verified file is awaiting removal.")
    return released(address, size)


class RestoreSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document: str


@app.post(
    "/api/items/{item_id}/source/restore", status_code=204, responses=NOT_IN_LIBRARY | NOT_HELD
)
def restore_source(
    item_id: str, restore: RestoreSource, owner: Owner, preferences: OwnerPreferences
) -> Response:
    english = preferences.interface_language == "en"
    changed = (
        "The archived revision is no longer current."
        if english
        else "当前版本已变更。请重新打开这篇资料。"
    )
    store = library_store()
    with store.read_transaction(owner) as transaction:
        library = Library(transaction)
        item = library.item(item_id)
        document = library.holding(item_id).document
    if document.id != restore.document or document.archive_url is None:
        return refusal(HTTPStatus.CONFLICT, changed)
    try:
        # Use only the recorded capture. Keep network I/O outside the transaction
        # and the intake lock, and never replace the text or create a new revision.
        with TemporaryDirectory(dir=store.work) as directory:
            file = Path(directory) / "original"
            with file.open("wb") as output:
                restore_capture(
                    item.origin,
                    document,
                    document.archive_url,
                    output,
                    proxy=settings.wayback_proxy,
                )
            with intake().quiesced(), store.write_transaction(owner) as transaction:
                library = Library(transaction)
                current_item = library.item(item_id)
                current = library.holding(item_id).document
                if (
                    current_item.added != item.added
                    or current_item.origin != item.origin
                    or current.id != document.id
                    or current.snapshot != document.snapshot
                    or current.archive_url != document.archive_url
                ):
                    return refusal(HTTPStatus.CONFLICT, changed)
                store.keep_snapshot(StagedSnapshot(name=document.snapshot, file=file))
                library.record_release(current, None)
    except (ArchiveRefused, OSError):
        return refusal(
            HTTPStatus.CONFLICT,
            "Could not restore the exact original. The archive link is still available."
            if english
            else "暂时无法恢复原件。存档链接仍保留。请稍后重试。",
        )
    return Response(status_code=HTTPStatus.NO_CONTENT)


@app.get("/api/items/{item_id}/source", responses=NOT_IN_LIBRARY, response_class=FileResponse)
def item_source(item_id: str, owner: Owner) -> FileResponse:
    store = library_store()
    with store.library(owner) as library:
        source = library.kept_source(item_id)
    return FileResponse(
        store.snapshot(source.snapshot), media_type=source.media_type, headers=SOURCE_HEADERS
    )


@app.get(
    "/api/documents/{document_id}/pictures/{name}",
    responses=NOT_IN_LIBRARY,
    response_class=FileResponse,
)
def document_picture(document_id: str, name: str, owner: Owner) -> FileResponse:
    # A picture the library keeps of a figure of one of the owner's documents, any revision of
    # an item, by the name the figure gives it. The library keeps one copy of a picture,
    # however many documents name it, and serves it only to one who holds such a document.
    store = library_store()
    with store.library(owner) as library:
        picture = library.kept_picture(document_id, name)
    return FileResponse(
        store.picture(picture.name), media_type=picture.media_type, headers=PICTURE_HEADERS
    )


@app.get(
    "/api/documents/{document_id}/collection",
    responses=NOT_IN_LIBRARY
    | {
        202: {
            "description": "Identification is pending",
            "content": {"application/json": {"schema": {"type": "null"}}},
        }
    },
)
def pdf_collection_kept(
    document_id: str, owner: Owner, response: Response
) -> pdf_collection.Collection | None:
    with library_store().read_transaction(owner) as transaction:
        library = Library(transaction)
        pdf_collection.require_pdf(library, document_id)
        result = pdf_collection.collection_of(library, document_id)
        if (result is None and pdf_recognition.queued(library, document_id) is not None) or (
            (result is None or not result.works)
            and intake().recognition.pending(owner, document_id)
        ):
            response.status_code = HTTPStatus.ACCEPTED
            return None
        return result


@app.post(
    "/api/documents/{document_id}/collection",
    responses=NOT_IN_LIBRARY | UPSTREAM_FAILED | UNREACHABLE,
)
def assess_pdf_collection(
    document_id: str,
    owner: Owner,
    retry_single: bool = False,
) -> pdf_collection.Collection:
    return intake().recognition.identify(owner, document_id, retry_single=retry_single)


@app.get("/api/documents/{document_id}/works/{start}/digest", responses=NOT_IN_LIBRARY)
def kept_pdf_work_digest(
    document_id: str, start: int, owner: Owner
) -> pdf_collection.WorkDigest | None:
    with library_store().library(owner) as library:
        pdf_collection.pdf_document(library, document_id)
        pdf_collection.work_of(library, document_id, start)
        return pdf_collection.digest_of(library, document_id, start)


@app.post(
    "/api/documents/{document_id}/works/{start}/digest",
    responses=NOT_IN_LIBRARY | UPSTREAM_FAILED | UNREACHABLE,
)
def digest_pdf_work(
    document_id: str,
    start: int,
    owner: Owner,
    preferences: OwnerPreferences,
    model: ChosenModel = None,
) -> pdf_collection.WorkDigest:
    with library_store().library(owner) as library:
        document = pdf_collection.pdf_document(library, document_id)
        work = pdf_collection.work_of(library, document_id, start)
    digest = pdf_collection.write_work(
        document,
        work,
        language_model(answering_with(model, preferences)),
        reading_language(preferences.reading_language),
    )
    with library_store().write_transaction(owner) as transaction:
        library = Library(transaction)
        pdf_collection.pdf_document(library, document_id)
        pdf_collection.keep_work_digest(library, document_id, start, digest)
    return digest


@app.get("/api/digest-styles")
def digest_styles() -> list[DigestStyleView]:
    # The styles a reader may choose a digest in, in the order they are offered.
    return [
        DigestStyleView(id=style, name=CUSTOM_NAME, description=CUSTOM_DESCRIPTION, custom=True)
        if style is DigestStyle.CUSTOM
        else DigestStyleView(
            id=style, name=RECIPES[style].name, description=RECIPES[style].description, custom=False
        )
        for style in DigestStyle
    ]


@app.get("/api/items/{item_id}/digests", responses=NOT_IN_LIBRARY)
def item_digests(item_id: str, owner: Owner, document: str | None = None) -> list[DigestView]:
    # One digest per style for the requested revision, or the current reading if omitted.
    with library_store().library(owner) as library:
        match library.item(item_id).reading:
            case Read(document=current):
                if document is not None and document != current:
                    library.item_document(item_id, document)
                kept = library.kept_digests(document if document is not None else current)
            case _:
                kept = []
    return [digest_view(digest) for digest in kept]


@app.post(
    "/api/items/{item_id}/digest",
    responses=NOT_IN_LIBRARY | IN_TRASH | UPSTREAM_FAILED | UNREACHABLE,
)
def write_digest(
    item_id: str,
    chosen: ChosenStyle,
    owner: Owner,
    preferences: OwnerPreferences,
    model: ChosenModel = None,
    document: str | None = None,
) -> DigestView:
    # Writes the digest of the item's document in the style chosen with the model chosen, in
    # the owner's reading language, and keeps it in place of the one of that style kept
    # before. A digest that cannot be written leaves that one as it was. While the item's 快讯
    # is written, the lists say so, and the queue of flashes leaves it to this writing.
    with library_store().read_transaction(owner) as transaction:
        if chosen.style is DigestStyle.FLASH:
            Marks(transaction).untrashed(item_id)
        library = Library(transaction)
        reading = library.item(item_id).reading
        if not isinstance(reading, Read):
            raise NotInLibrary(f"item {item_id} has no document in the library")
        target = document if document is not None else reading.document
        current = target == reading.document
        # Only the current title is kept on the item. A historical prompt takes its
        # contents, including its headings, entirely from the requested revision.
        holding = Holding(
            title=reading.title if current else "", document=library.item_document(item_id, target)
        )
    model_asked = language_model(answering_with(model, preferences))
    language = reading_language(preferences.reading_language)
    if not current or chosen.style is not DigestStyle.FLASH:
        return digest_view(written_digest(holding, owner, chosen, model_asked, language))
    with flash_queue().written_for_reader(owner, item_id):
        return digest_view(written_digest(holding, owner, chosen, model_asked, language))


class FlashesAsked(BaseModel):
    # The items whose flashes a reader asks for, by their ids.
    model_config = ConfigDict(extra="forbid")

    items: Annotated[list[str], Field(max_length=MOST_FLASHES_ASKED)]


@app.get("/api/flashes")
def item_flashes(
    owner: Owner,
    items: Annotated[list[str], Query(max_length=MOST_FLASHES_ASKED, description=ITEMS_NAMED)],
) -> list[ItemFlash]:
    # How the flash of each item named stands, in the order named, of those of the owner's
    # items that are read in; in the trash only previously written flashes are shown.
    with library_store().read_transaction(owner) as transaction:
        return flash_queue().states(transaction, items)


@app.post("/api/flashes")
def ask_flashes(asked: FlashesAsked, owner: Owner) -> list[ItemFlash]:
    # The flash of each item named that holds a document without one, and that neither waits
    # nor is being written, waits in the queue to be written in the background by the model
    # that writes the owner's digests, in the owner's reading language; one that failed is
    # asked for again. Answers how each stands then, as GET does.
    return flash_queue().ask_for(owner, asked.items)


@app.get("/api/items/{item_id}/translation", responses=NOT_IN_LIBRARY)
def item_translation(item_id: str, owner: Owner, preferences: OwnerPreferences) -> TranslationView:
    # The translation of the item's document into the owner's reading language, as far as it
    # has come; nothing is started.
    language = reading_language(preferences.reading_language)
    return translation_view(translator().standing(owner, item_id, language))


@app.get("/api/models")
def models_offered() -> ModelsView:
    return ModelsView(
        models=[
            ModelView(
                name=name,
                ready=is_ready(name),
                chat_efforts=settings.chat_efforts(name),
                default_chat_effort=settings.default_chat_effort(name),
            )
            for name in offered_models()
        ],
        translation=settings.translation_model,
        answering=settings.model,
    )


@app.put("/api/items/{item_id}/translation", responses=NOT_IN_LIBRARY)
def ensure_translation(
    item_id: str, owner: Owner, preferences: OwnerPreferences, model: ChosenModel = None
) -> TranslationView:
    # Starts the translation into the owner's reading language with the model chosen unless it
    # is under way, done or unneeded. One that stopped goes on from the blocks it has, with
    # that model.
    language = reading_language(preferences.reading_language)
    started = translator().ensure(owner, item_id, language, translating_with(model, preferences))
    return translation_view(started)


@app.post("/api/items/{item_id}/translation", responses=NOT_IN_LIBRARY)
def translate_anew(
    item_id: str, owner: Owner, preferences: OwnerPreferences, model: ChosenModel = None
) -> TranslationView:
    # Starts the translation into the owner's reading language from its first block with the
    # model chosen, in place of what was translated into it before.
    language = reading_language(preferences.reading_language)
    started = translator().anew(owner, item_id, language, translating_with(model, preferences))
    return translation_view(started)


@app.post(
    "/api/items/{item_id}/translation/blocks/{block_number}",
    responses=NOT_IN_LIBRARY | UPSTREAM_FAILED | NOT_ASKED | UNREACHABLE,
)
def retranslate_block(
    item_id: str,
    block_number: BlockNumber,
    owner: Owner,
    preferences: OwnerPreferences,
    model: ChosenModel = None,
) -> TranslatedBlock:
    # Translates one block of the translation into the owner's reading language again with
    # the model chosen for digests and answers, and keeps the result in place of the block's
    # earlier translation. A translation that was never asked for, or that is not needed, has
    # no block to translate again.
    language = reading_language(preferences.reading_language)
    return translator().retranslated(
        owner, item_id, language, block_number, answering_with(model, preferences)
    )


@app.get("/api/preferences")
def preferences_applied(preferences: OwnerPreferences) -> Preferences:
    # The owner's preferences as they apply, each the owner's choice or its default.
    return preferences


@app.patch("/api/preferences")
def change_preferences(change: PreferencesChange, owner: Owner) -> Preferences:
    # The preferences the change names become what it gives; a language or a model that is
    # not offered, or a model that cannot be reached, is refused.
    with library_store().write_transaction(owner) as transaction:
        shelf = PreferenceShelf(transaction)
        before = shelf.chosen()
        updates = change.model_dump(exclude_unset=True)
        # A change in one window must not overwrite another model's choice. A null for
        # one model restores its default, a null for the whole preference clears them all.
        if "chat_efforts" in updates:
            efforts = {} if change.chat_efforts is None else before.chat_efforts.copy()
            for name, effort in (change.chat_efforts or {}).items():
                if effort is None:
                    efforts.pop(name, None)
                else:
                    efforts[name] = effort
            updates["chat_efforts"] = efforts
        chosen = before.model_copy(update=updates)
        shelf.keep(chosen)
    return applied(chosen, preference_defaults())


@app.get("/api/languages")
def languages_offered() -> LanguagesView:
    return LanguagesView(
        languages=[language_view(language) for language in READING_LANGUAGES],
        default=settings.language,
    )


@cache
def kept_pages() -> KeptPages:
    return KeptPages(room=PAGES_KEPT)


def framed_item_page(item_id: str, owner: str) -> FramedPage:
    # The page of an item that was read from a web page; any other item has none. The page is
    # built from the very document read here, and kept under that document's name.
    store = library_store()
    with store.library(owner) as library:
        origin = library.item(item_id).origin
        document = library.holding(item_id).document
    if document.archive_url is not None or document.media_type != HTML_MEDIA_TYPE:
        raise NotInLibrary(f"item {item_id} was not read from a web page")
    return kept_pages().page(owner, document, origin, store.snapshot(document.snapshot))


@app.get(PAGE_PATH, responses=NOT_IN_LIBRARY | PASS_REFUSED | SERVED_PAGE, response_class=Response)
@app.head(PAGE_PATH, responses=NOT_IN_LIBRARY | PASS_REFUSED | SERVED_PAGE, response_class=Response)
def item_page(
    item_id: str,
    given_pass: Annotated[str | None, Query(alias=PASS_PARAMETER, description=PAGE_PASS)] = None,
) -> Response:
    # The page that a pass opens, whoever asks for it: the pass names the owner whose page it is,
    # and the app that may show it in a frame.
    signed = checked_pass(
        pass_key(library_store().directory), given_pass, item_id, datetime.now(UTC)
    )
    with library_store().library(signed.owner) as library:
        held = bool(library.sought(item_id))
    if not held:
        raise PassRefused(PassRefusal.NOT_HELD)
    page = framed_item_page(item_id, signed.owner)
    policy = f"{PAGE_SANDBOX}; {PAGE_POLICY}; {FRAMED_BY} {signed.origin}"
    return Response(
        page.html, media_type=HTML_MEDIA_TYPE, headers={CONTENT_POLICY: policy, **PAGE_HEADERS}
    )


@app.get("/api/items/{item_id}/page/blocks", responses=NOT_IN_LIBRARY)
def item_page_blocks(
    item_id: str, owner: Owner, origin: Annotated[WebOrigin, Query(description=APP_ORIGIN)]
) -> PageBlocks:
    placed = framed_item_page(item_id, owner).placed
    given_pass = issued_pass(
        pass_key(library_store().directory), owner, item_id, origin, datetime.now(UTC)
    )
    opened = f"{PAGE_PATH.format(item_id=item_id)}?{urlencode({PASS_PARAMETER: given_pass})}"
    return PageBlocks(
        address=f"{settings.page_origin or ''}{opened}",
        block_attribute=BLOCK_ATTRIBUTE,
        cell_attribute=CELL_ATTRIBUTE,
        placed=placed,
    )


def told(
    progress: Iterator[Searched | Drafted | Turn],
    owner: str,
    kept: Callable[[OwnerTransaction], KeptTurns],
) -> Iterator[ChatEvent]:
    # What an answer sends as it is written, and last the turn, kept before it is sent, or
    # why no answer came: the model's failure, or a search of the library that failed with
    # the index. A reader who leaves before then leaves nothing kept. Any other failure of
    # infonium's own is not told as an answer: it ends the lines without a last event.
    try:
        for step in progress:
            match step:
                case Searched() | Drafted():
                    yield step
                case Turn():
                    with library_store().transaction(owner) as transaction:
                        kept(transaction).keep_turn(step)
                    yield Answered(turn=step)
    except MODEL_FAILURES as failure:
        yield Unanswered(reason=kept_reason(failure, owner))
    except IndexFailed:
        yield Unanswered(reason=SEARCH_FAILED)


@app.get("/api/items/{item_id}/conversation", responses=NOT_IN_LIBRARY)
def item_conversation(item_id: str, owner: Owner) -> Conversation:
    # An item without a document has no conversation.
    with library_store().transaction(owner) as transaction:
        Library(transaction).holding(item_id)
        return Conversation(turns=item_turns(transaction, item_id).turns())


@app.post("/api/items/{item_id}/conversation", responses=NOT_IN_LIBRARY | ANSWERING | UNREACHABLE)
def ask_about_item(
    item_id: str,
    question: Question,
    owner: Owner,
    questioned: QuestionedItem,
    ending: AnswerEnding,
    answerer: Answerer,
) -> Iterator[ChatEvent]:
    # Answers a question about the item's document, after the questions asked of it before,
    # with the model chosen. What happens on the way is sent as it happens, each event a line
    # of JSON.
    yield from told(
        answer_progress(answerer, questioned.holding, questioned.turns, question.text, ending),
        owner,
        lambda transaction: item_turns(transaction, item_id),
    )


@app.delete(
    "/api/items/{item_id}/conversation",
    responses=NOT_IN_LIBRARY | ANSWERING,
    status_code=HTTPStatus.NO_CONTENT,
)
def forget_item_conversation(item_id: str, owner: Owner) -> None:
    # A conversation that is answering is not forgotten: the answer would be kept after it.
    with (
        answering().claimed(ItemConversation(owner=owner, item_id=item_id), ITEM_BUSY),
        library_store().transaction(owner) as transaction,
    ):
        Library(transaction).holding(item_id)
        item_turns(transaction, item_id).forget()


def questioned_library(owner: Owner) -> Iterator[list[Turn]]:
    # The owner's conversation about the library, held for a question until the question's
    # response has been sent, with its turns before the question. A conversation that is
    # answering is refused before a line of the answer is sent.
    with answering().claimed(LibraryConversation(owner=owner), LIBRARY_BUSY):
        with library_store().transaction(owner) as transaction:
            turns = library_turns(transaction).turns()
        yield turns


QuestionedLibrary = Annotated[list[Turn], Depends(questioned_library)]


@app.get("/api/conversation")
def library_conversation(owner: Owner) -> Conversation:
    with library_store().transaction(owner) as transaction:
        return Conversation(turns=library_turns(transaction).turns())


@app.post("/api/conversation", responses=ANSWERING | UNREACHABLE)
def ask_about_library(
    question: Question,
    owner: Owner,
    turns: QuestionedLibrary,
    ending: AnswerEnding,
    answerer: Answerer,
) -> Iterator[ChatEvent]:
    # Answers a question about everything the library holds, after the questions asked of
    # the library before, with the model chosen, and sends its events the same way. The
    # model searches and reads the library's blocks with tools that change nothing.
    shelf = library_shelf(library_store(), block_index(), owner)
    yield from told(
        library_answer_progress(answerer, shelf, turns, question.text, ending),
        owner,
        library_turns,
    )


@app.delete("/api/conversation", responses=ANSWERING, status_code=HTTPStatus.NO_CONTENT)
def forget_library_conversation(owner: Owner) -> None:
    # A conversation that is answering is not forgotten: the answer would be kept after it.
    with (
        answering().claimed(LibraryConversation(owner=owner), LIBRARY_BUSY),
        library_store().transaction(owner) as transaction,
    ):
        library_turns(transaction).forget()


def highlight_view(shown: ShownHighlight) -> HighlightView:
    highlight = shown.highlight
    return HighlightView(
        id=highlight.id,
        item=highlight.item_id,
        revision=shown.marked.revision,
        passage=highlight.passage,
        standing=shown.marked.standing,
        comment=highlight.comment,
        made=highlight.made,
    )


def note_view(shown: ShownNote) -> NoteView:
    return NoteView(
        id=shown.text.id,
        edition=shown.text.edition,
        title=shown.text.title,
        markdown=shown.text.markdown,
        passages=[
            LinkedPassage(
                id=linked.note_passage.id,
                item=linked.item_id,
                title=linked.title,
                revision=linked.marked.revision,
                passage=linked.note_passage.passage,
                standing=linked.marked.standing,
            )
            for linked in shown.passages
        ],
        deleted=shown.deleted,
        made=shown.text.made,
        changed=shown.text.changed,
        pinned=shown.pinned,
    )


def note_entry(listing: NoteListing) -> NoteEntry:
    return NoteEntry(
        id=listing.id,
        title=listing.title,
        opening=listing.opening,
        made=listing.made,
        changed=listing.changed,
        pinned=listing.pinned,
        items=listing.items,
    )


def found_view(found: FoundItem | FoundNote) -> FoundItemView | FoundNote:
    match found:
        case FoundItem():
            return FoundItemView(
                id=found.id,
                media=media_of(found.media_type),
                title=found.title,
                origin=found.origin,
                added=found.added,
                passage=found.passage,
            )
        case _:
            return found


def findings_view(findings: Findings) -> FindingsView:
    return FindingsView(
        building=findings.building,
        items=findings.items,
        notes=findings.notes,
        found=[found_view(found) for found in findings.found],
        more=findings.more,
    )


@app.get("/api/items/{item_id}/highlights", responses=NOT_IN_LIBRARY)
def item_highlights(item_id: str, owner: Owner) -> list[HighlightView]:
    # The highlights of an item: first those that stand in the document it holds now, in the
    # order of that document, then those it has lost, in the order they were made.
    with library_store().transaction(owner) as transaction:
        return [highlight_view(shown) for shown in Highlights(transaction).of_item(item_id)]


@app.post("/api/items/{item_id}/highlights", responses=NOT_IN_LIBRARY | NOT_HELD)
def make_highlight(item_id: str, draft: HighlightDraft, owner: Owner) -> HighlightView:
    # Marks a passage of a revision of the item. The passage is refused unless its document
    # is a revision of the item and holds it as given.
    with library_store().transaction(owner) as transaction:
        shown = Highlights(transaction).mark(item_id, draft, datetime.now(UTC))
    return highlight_view(shown)


@app.put("/api/items/{item_id}/highlights/{highlight_id}/comment", responses=NOT_IN_LIBRARY)
def comment_highlight(
    item_id: str, highlight_id: str, comment: Comment, owner: Owner
) -> HighlightView:
    # Puts what the reader notes on a highlight in place of what was noted before.
    with library_store().transaction(owner) as transaction:
        shown = Highlights(transaction).keep_comment(item_id, highlight_id, comment)
    return highlight_view(shown)


@app.delete(
    "/api/items/{item_id}/highlights/{highlight_id}",
    responses=NOT_IN_LIBRARY,
    status_code=HTTPStatus.NO_CONTENT,
)
def remove_highlight(item_id: str, highlight_id: str, owner: Owner) -> None:
    with library_store().transaction(owner) as transaction:
        Highlights(transaction).remove(item_id, highlight_id)


@app.get("/api/highlights")
def library_highlights(owner: Owner) -> list[ItemHighlights]:
    # Every item of the library that has highlights, with them, the item marked last first;
    # an item's highlights are in the order its own list gives them.
    with library_store().transaction(owner) as transaction:
        marked = Highlights(transaction).of_library()
    return [
        ItemHighlights(
            item=item.item_id,
            title=item.title,
            highlights=[highlight_view(shown) for shown in item.highlights],
        )
        for item in marked
    ]


@app.get("/api/notes")
def list_notes(owner: Owner) -> list[NoteEntry]:
    # The notes of the library, the one changed last first.
    with library_store().transaction(owner) as transaction:
        listed = Notes(transaction).listed()
    return [note_entry(note) for note in listed]


@app.post("/api/notes", responses=NOT_IN_LIBRARY | NOT_HELD)
def write_note(draft: NoteDraft, owner: Owner) -> NoteView:
    # Keeps a new note. A passage is refused unless its document is in the library and holds
    # it as given.
    with library_store().transaction(owner) as transaction:
        shown = Notes(transaction).write(draft, datetime.now(UTC))
    return note_view(shown)


@app.get("/api/notes/{note_id}", responses=NOT_IN_LIBRARY)
def read_note(note_id: str, owner: Owner) -> NoteView:
    with library_store().transaction(owner) as transaction:
        shown = Notes(transaction).shown(note_id)
    return note_view(shown)


@app.put("/api/notes/{note_id}", responses=NOT_IN_LIBRARY | NOT_HELD | STALE)
def rewrite_note(note_id: str, draft: NoteDraft, owner: Owner) -> NoteView:
    # Puts the draft in place of what the note held: its title, its Markdown and its passages.
    # A draft is taken only of a later edition than the note holds; one that is not is
    # refused, once the note is found, before its passages are looked at.
    with library_store().transaction(owner) as transaction:
        shown = Notes(transaction).rewrite(note_id, draft, datetime.now(UTC))
    return note_view(shown)


@app.put("/api/notes/{note_id}/pinned", responses=NOT_IN_LIBRARY)
def pin_note(note_id: str, pinning: Pinning, owner: Owner) -> NoteEntry:
    # Pins the note, or unpins it. A note pinned already keeps when it was pinned, and one that
    # is not stays so; neither changes the note's text, its edition or when it was changed.
    with library_store().write_transaction(owner) as transaction:
        notes = Notes(transaction)
        listing = notes.pin(note_id, datetime.now(UTC)) if pinning.pinned else notes.unpin(note_id)
    return note_entry(listing)


@app.delete("/api/notes/{note_id}", responses=NOT_IN_LIBRARY, status_code=HTTPStatus.NO_CONTENT)
def remove_note(note_id: str, owner: Owner) -> None:
    with library_store().transaction(owner) as transaction:
        Notes(transaction).remove(note_id)


@app.get("/api/search", responses=UNREACHABLE)
def search_library(
    query: Annotated[SearchQuery, Query(max_length=QUERY_CHARACTERS)],
    owner: Owner,
    preferences: OwnerPreferences,
    kind: Sought = Sought.ALL,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MOST_FOUND)] = FOUND_PER_PAGE,
) -> FindingsView:
    # A page of the owner's items, notes or both that hold every word of the query between
    # their titles, their text and their translations into the reading language, best first:
    # those whose title holds every word, then by how many of the words they hold and how rare
    # those are, a title's above a text's, then the one added or changed last.
    language = reading_language(preferences.reading_language).name
    return findings_view(finder().search(owner, query, kind, language, offset, limit))


def folder_view(folder: Folder) -> FolderView:
    return FolderView(id=folder.id, name=folder.name, added=folder.added)


@app.get("/api/folders")
def list_folders(owner: Owner) -> list[FolderView]:
    # The owner's folders, the one added first first.
    with library_store().transaction(owner) as transaction:
        listed = Folders(transaction).listed()
    return [folder_view(folder) for folder in listed]


@app.post("/api/folders", responses=NAME_TAKEN)
def make_folder(draft: FolderDraft, owner: Owner) -> FolderView:
    # Keeps a folder of the name, which no other folder of the owner's may have.
    with library_store().write_transaction(owner) as transaction:
        folder = Folders(transaction).make(draft, datetime.now(UTC))
    return folder_view(folder)


@app.patch("/api/folders/{folder_id}", responses=NOT_IN_LIBRARY | NAME_TAKEN)
def rename_folder(folder_id: str, draft: FolderDraft, owner: Owner) -> FolderView:
    # Gives the folder the name, which no other folder of the owner's may have. A folder
    # renamed to its own name is answered unchanged.
    with library_store().write_transaction(owner) as transaction:
        folder = Folders(transaction).rename(folder_id, draft)
    return folder_view(folder)


@app.delete("/api/folders/{folder_id}", responses=NOT_IN_LIBRARY, status_code=HTTPStatus.NO_CONTENT)
def dissolve_folder(folder_id: str, owner: Owner) -> None:
    # Removes the folder and every placement in it. Its subscriptions and items stay, in no
    # folder.
    with library_store().write_transaction(owner) as transaction:
        Folders(transaction).dissolve(folder_id)


@app.put("/api/placements", responses=NOT_IN_LIBRARY | FOLLOWING, status_code=HTTPStatus.NO_CONTENT)
def place(placing: Placing, owner: Owner) -> None:
    # Places every subscription and item named in the folder, or in none. The whole request is
    # refused, and nothing changes, where the folder, a subscription or an item is not the
    # owner's, or where an item named follows its subscription.
    with library_store().write_transaction(owner) as transaction:
        Folders(transaction).place(placing)


def schedule_running() -> None:
    # Once the schedule has stopped on a fault, every operation on subscriptions is refused
    # with it, so that the reader is told where they look.
    poller().raise_failure()


# The operations on subscriptions, each of which may be answered that the schedule stopped.
subscriptions = APIRouter(dependencies=[Depends(schedule_running)], responses=SCHEDULE_STOPPED)


@subscriptions.get("/api/subscriptions")
def list_subscriptions(owner: Owner) -> list[SubscriptionView]:
    # The owner's subscriptions, the one added last first.
    with library_store().read_transaction(owner) as transaction:
        counted = Subscriptions(transaction).every_counted()
        placed = Folders(transaction).placed()
    return [subscription_view(subscription, placed) for subscription in counted]


@subscriptions.post("/api/subscriptions", responses=NO_FEED | NOT_IN_LIBRARY)
def subscribe(draft: SubscriptionDraft, owner: Owner) -> SubscriptionView:
    # Finds the feed the address leads to, reads it, and keeps a subscription to it that
    # follows it in the way the draft gives, placed in the draft's folder, and lists the
    # postings the feed holds now; the newest of them, as many as the draft says, are admitted
    # to the library. A feed the owner is subscribed to already is answered as that
    # subscription, unchanged. An address that leads to no feed that can be read is refused
    # with the reason, and a folder that is not the owner's as not in the library; either way
    # nothing is kept.
    return subscription_view(poller().subscribe(owner, draft), placed_now(owner))


class OpmlResponse(Response):
    media_type = "text/x-opml"


@subscriptions.get("/api/subscriptions/opml", response_class=OpmlResponse)
def download_subscriptions(owner: Owner) -> OpmlResponse:
    with library_store().read_transaction(owner) as transaction:
        return OpmlResponse(
            export_opml(transaction),
            headers={
                "Content-Disposition": 'attachment; filename="infonium.opml"',
                "Cache-Control": "private, no-store",
            },
        )


@subscriptions.post("/api/subscriptions/opml", responses=NO_FEED)
def import_subscription(entry: OpmlFeed, owner: Owner) -> bool:
    # True only for the request that added this feed.
    return poller().import_feed(owner, entry.address, entry.group, page=entry.page)


@subscriptions.get("/api/subscriptions/{subscription_id}", responses=NOT_IN_LIBRARY)
def read_subscription(subscription_id: str, owner: Owner) -> SubscriptionView:
    with library_store().read_transaction(owner) as transaction:
        counted = Subscriptions(transaction).counted(subscription_id)
        placed = Folders(transaction).placed()
    return subscription_view(counted, placed)


@subscriptions.put("/api/subscriptions/{subscription_id}/page", responses=NO_FEED | NOT_IN_LIBRARY)
def choose_page_rule(subscription_id: str, rule: PageRule, owner: Owner) -> SubscriptionView:
    # Recheck the new rule before replacing the old one. The subscription and
    # everything the reader has already read from it keep their identities.
    return subscription_view(poller().change_page(owner, subscription_id, rule), placed_now(owner))


@subscriptions.put("/api/subscriptions/{subscription_id}/follows", responses=NOT_IN_LIBRARY)
def choose_follows(subscription_id: str, choice: FollowsChoice, owner: Owner) -> SubscriptionView:
    # Sets how the subscription follows its feed from now on. Pausing it keeps the way it had,
    # which it resumes with, and a way resumes a paused one with that way. The interface pauses,
    # resumes and chooses a way by the two operations below.
    return subscription_view(
        poller().follow(owner, subscription_id, choice.follows), placed_now(owner)
    )


@subscriptions.put("/api/subscriptions/{subscription_id}/paused", responses=NOT_IN_LIBRARY)
def pause_subscription(subscription_id: str, choice: PauseChoice, owner: Owner) -> SubscriptionView:
    # Pauses the subscription, keeping the way it follows its feed for it to resume with, or
    # resumes it with the way kept; one paused before ways were kept resumes listing what is new.
    # A subscription paused already, or not paused, stays as it is.
    return subscription_view(
        poller().pause(owner, subscription_id, choice.paused), placed_now(owner)
    )


@subscriptions.put("/api/subscriptions/{subscription_id}/way", responses=NOT_IN_LIBRARY)
def choose_way(subscription_id: str, choice: WayChoice, owner: Owner) -> SubscriptionView:
    # Sets the way the subscription follows its feed: from now on where it is not paused, and
    # as the way it resumes with where it is, which leaves it paused.
    return subscription_view(
        poller().choose_way(owner, subscription_id, choice.way), placed_now(owner)
    )


@subscriptions.post("/api/subscriptions/{subscription_id}/poll", responses=NOT_IN_LIBRARY)
def poll_subscription(subscription_id: str, owner: Owner) -> SubscriptionView:
    # Starts a poll of the subscription's feed now, whenever the next was due and though the
    # subscription be paused. Where a poll is under way already, that one goes on and no
    # other starts. The answer shows the poll under way; its end is read from the
    # subscription.
    return subscription_view(poller().poll_now(owner, subscription_id), placed_now(owner))


@subscriptions.put("/api/subscriptions/{subscription_id}/seen", responses=NOT_IN_LIBRARY)
def see_subscription(subscription_id: str, owner: Owner) -> SubscriptionView:
    # Takes every item of the subscription's postings that is read and not seen for seen now.
    with library_store().transaction(owner) as transaction:
        subscriptions = Subscriptions(transaction)
        subscriptions.see(subscription_id, datetime.now(UTC))
        counted = subscriptions.counted(subscription_id)
        placed = Folders(transaction).placed()
    return subscription_view(counted, placed)


@subscriptions.delete(
    "/api/subscriptions/{subscription_id}",
    responses=NOT_IN_LIBRARY,
    status_code=HTTPStatus.NO_CONTENT,
)
def unsubscribe(subscription_id: str, owner: Owner) -> None:
    # Removes the subscription and the list of its postings. The items it brought stay in the
    # library, in the folder the subscription was in, or in none.
    poller().unsubscribe(owner, subscription_id)


@subscriptions.get("/api/subscriptions/{subscription_id}/unseen", responses=NOT_IN_LIBRARY)
def unseen_items(
    subscription_id: str, owner: Owner, dates: bool = False
) -> list[str] | dict[str, AwareDatetime | date | None]:
    # The items the subscription's count of unseen counts, by their ids: those its postings stand
    # for that a subscription brought, whichever it was, that are read and that the reader has
    # not seen. Its new items alone are listed from these.
    with library_store().read_transaction(owner) as transaction:
        listed = Subscriptions(transaction)
        return (
            listed.unseen_dates(subscription_id) if dates else listed.unseen_items(subscription_id)
        )


@subscriptions.get("/api/subscriptions/{subscription_id}/postings", responses=NOT_IN_LIBRARY)
def subscription_postings(
    subscription_id: str,
    owner: Owner,
    before: Annotated[
        PostingNumber | None,
        Query(
            description="Only postings older than the one of this number; without it, the newest"
        ),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=MOST_POSTINGS_LISTED)] = POSTINGS_LISTED,
) -> list[PostingView]:
    # The postings the subscription lists, the newest first, as many as the limit at most.
    with library_store().read_transaction(owner) as transaction:
        page = Subscriptions(transaction).page(subscription_id, before, limit)
        placed = Folders(transaction).placed()
        marked = Marks(transaction).marked()
    return [posting_view(shown, placed, marked) for shown in page]


@subscriptions.post(
    "/api/subscriptions/{subscription_id}/postings/{number}/reading", responses=NOT_IN_LIBRARY
)
def read_posting(subscription_id: str, number: PostingNumber, owner: Owner) -> PostingView:
    # Has the posting read at the reader's word: one that is not admitted, that waits, or whose
    # item was deleted for good, is admitted to the library now, and one whose item's reading
    # failed is read again, unless the item is in the trash. One whose item is being read, or is
    # read, is answered as it stands.
    shown = poller().read_posting(owner, subscription_id, number)
    return posting_view(shown, placed_now(owner), marked_now(owner))


app.include_router(subscriptions)


class AccountView(BaseModel):
    # An account as the one signed in to it sees it, with its owner id, which a page sends with
    # its requests to say whose they are (PAGE_ACCOUNT).
    owner: str
    name: str
    admin: bool
    welcomed: bool


class SessionKind(StrEnum):
    SINGLE_USER = "single_user"
    SIGNED_OUT = "signed_out"
    SIGNED_IN = "signed_in"


class SingleUser(Tagged):
    # Accounts are off: nobody signs in, and every request is the owner local's.
    kind: Literal[SessionKind.SINGLE_USER] = SessionKind.SINGLE_USER


class SignedOut(Tagged):
    # Accounts are on, and the request carries no session that lasts.
    kind: Literal[SessionKind.SIGNED_OUT] = SessionKind.SIGNED_OUT


class SignedIn(Tagged):
    kind: Literal[SessionKind.SIGNED_IN] = SessionKind.SIGNED_IN
    account: AccountView


SessionView = Annotated[SingleUser | SignedOut | SignedIn, Field(discriminator="kind")]


def account_view(account: Account) -> AccountView:
    return AccountView(
        owner=account.owner, name=account.name, admin=account.admin, welcomed=account.welcomed
    )


def client_address(request: Request) -> str:
    # The address a request's failed attempts are counted from: the client's, as the server
    # names it, which behind a proxy the server trusts is the one the proxy names.
    return UNNAMED_CLIENT if request.client is None else request.client.host


def accounts_on() -> None:
    if not settings.accounts:
        raise AccountRefused(RefusalKind.ACCOUNTS_OFF, ACCOUNTS_ARE_OFF)


def admin_alone(owner: Owner) -> None:
    if not account_store().account(owner).admin:
        raise AccountRefused(RefusalKind.NOT_ADMIN, ADMIN_ALONE)


@app.get(SESSION_PATH)
def session_now(request: Request) -> SessionView:
    # Whether accounts are on, and whose session the request carries, if any.
    if not settings.accounts:
        return SingleUser()
    owner: str | None = request.state.owner
    if owner is None:
        return SignedOut()
    return SignedIn(account=account_view(account_store().account(owner)))


# Every other operation on accounts is refused while accounts are off.
accounts = APIRouter(
    dependencies=[Depends(accounts_on)], responses=account_refusals(HTTPStatus.FORBIDDEN)
)


@accounts.post(SESSION_PATH, responses=account_refusals(HTTPStatus.TOO_MANY_REQUESTS))
def sign_in(signing_in: SignIn, request: Request, response: Response) -> AccountView:
    # Signs in, with a session of a new token, which its cookie carries.
    token = new_token()
    account = account_store().sign_in(
        signing_in, client_address(request), throttle(), token, datetime.now(UTC)
    )
    give_session(response, request, token)
    return account_view(account)


@accounts.delete(SESSION_PATH, status_code=HTTPStatus.NO_CONTENT)
def sign_out(request: Request, response: Response) -> None:
    account_store().end_session(request.cookies[session_cookie(request)])
    forget_session(response, request)


@accounts.post(
    ACCOUNTS_PATH,
    responses=account_refusals(
        HTTPStatus.BAD_REQUEST, HTTPStatus.CONFLICT, HTTPStatus.TOO_MANY_REQUESTS
    ),
)
def register(registration: Registration, request: Request, response: Response) -> AccountView:
    # Makes an account by an invite code, and signs in to it, with a session of a new token.
    token = new_token()
    account = account_store().register(
        registration, client_address(request), throttle(), token, datetime.now(UTC)
    )
    give_session(response, request, token)
    return account_view(account)


@accounts.put(
    "/api/account/password",
    status_code=HTTPStatus.NO_CONTENT,
    responses=account_refusals(HTTPStatus.BAD_REQUEST, HTTPStatus.TOO_MANY_REQUESTS),
)
def change_password(change: PasswordChange, request: Request, owner: Owner) -> None:
    # The account's other sessions end; the request's goes on.
    account_store().change_password(
        owner,
        change,
        client_address(request),
        throttle(),
        request.cookies[session_cookie(request)],
    )


@accounts.post("/api/account/welcomed")
def mark_welcomed(owner: Owner) -> AccountView:
    return account_view(account_store().welcome(owner))


# The invite codes, which the admin alone makes, lists and revokes.
invites = APIRouter(
    dependencies=[Depends(accounts_on), Depends(admin_alone)],
    responses=account_refusals(HTTPStatus.FORBIDDEN),
)


@invites.get("/api/invites")
def list_invites() -> list[ListedInvite]:
    # Every code, the one made last first.
    return account_store().invites(datetime.now(UTC))


@invites.post("/api/invites")
def make_invite(draft: InviteDraft, owner: Owner) -> NewInvite:
    # A new code, shown in this answer alone: the library keeps only its hash.
    return account_store().make_invite(owner, draft, datetime.now(UTC))


@invites.delete(
    "/api/invites/{invite_id}",
    status_code=HTTPStatus.NO_CONTENT,
    responses=NOT_IN_LIBRARY | account_refusals(HTTPStatus.CONFLICT),
)
def revoke_invite(invite_id: str) -> None:
    account_store().revoke_invite(invite_id, datetime.now(UTC))


def plugin_service() -> plugin_auth.Plugins:
    accounts_on()
    return plugin_auth.Plugins(account_store(), settings.plugin_clients, throttle())


app.state.plugin_service = plugin_service
app.include_router(plugin_auth.management)
app.include_router(accounts)
app.include_router(invites)


def plugin_overview(owner: str, holding: Holding) -> Digest:
    preferences = owner_preferences(owner)
    return compose_digest(
        holding,
        RecipeChoice(style=DigestStyle.OVERVIEW),
        language_model(preferences.answering_model),
        reading_language(preferences.reading_language),
    )


connector_api = APIRouter()
connector_api.include_router(plugin_auth.pairing)
connector_api.include_router(
    plugin_items.routes(lambda: intake(), plugin_overview, lambda: settings.plugin_digests_per_day)
)
app.include_router(connector_api)
