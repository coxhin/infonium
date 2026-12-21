import logging
import mimetypes
import time
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, date, datetime
from functools import cached_property, partial
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread
from urllib.parse import urldefrag, urlsplit

import filetype
import httpx
from pydantic import BaseModel, HttpUrl

from infonium import (
    browser,
    captions,
    egress,
    guard,
    media,
    pdf,
    recording,
    speech,
    webpage,
    webpictures,
)
from infonium.announcement import Announcement
from infonium.document import (
    BROKEN_OFF_SOURCE,
    CONTENT_TYPE,
    FETCH_TIMEOUT_SECONDS,
    HTML_MEDIA_TYPE,
    LITTLE_TEXT_WORDS,
    NOT_PUBLIC_SOURCE,
    OVERDUE_SOURCE,
    OVERSIZE_SOURCE,
    PAGE_MEDIA_TYPES,
    PDF_MEDIA_TYPE,
    UNDECLARED,
    UNFETCHED,
    UNKNOWN_MEDIA_TYPE,
    UNREACHABLE,
    USER_AGENT,
    Block,
    Extracted,
    KeptPicture,
    MediaType,
    UnreadableSource,
    declared_media_type,
    document_of,
    error_status,
    error_text,
    is_recording,
    turned_away,
    word_count,
)
from infonium.flashes import FlashQueue
from infonium.library import (
    FirstUnderway,
    Item,
    KeptSource,
    Library,
    LibraryStore,
    Link,
    Origin,
    OwnerTransaction,
    Read,
    Reading,
    StagedPicture,
    Subscribed,
    Upload,
    arrival_of,
    is_underway,
    item_identity,
    item_with,
    missing_item,
    reading_arrived,
    reading_begun,
    reading_failed,
    reading_settled,
    reading_started,
)
from infonium.pdf_recognition import Recognition, possible_collection
from infonium.publication_backfill import backfill_publications
from infonium.reasons import kept_reason
from infonium.speakers.attribution import with_speakers
from infonium.speakers.engine import heard_turns
from infonium.speakers.given import GivenNames
from infonium.speakers.namer import AwaitedNaming, Namer
from infonium.speakers.turns import speaker_turns
from infonium.subscriptions.subscription import Subscriptions
from infonium.transcript import Transcript, transcript_blocks

# The longest a fetch may take in all, and the most it may bring.
FETCH_LIMIT_SECONDS = 600.0
# A fetch that no connection was made for: the name of a host had no address, or the host did
# not take the connection.
UNCONNECTED = (httpx.ConnectError, httpx.ConnectTimeout)
FETCH_LIMIT_BYTES = 2 * 1024**3
FETCHED_FILE = "source"
PAGE_OPENINGS = (b"<!doctype html", b"<html")
# The kinds of source a reader can be shown as they arrived, before anything is read from them.
SHOWN_AS_ARRIVED = frozenset({PDF_MEDIA_TYPE})
OPENING_BYTES = 1024
# How much of a file tells what it is: the bytes filetype reads of one.
SORTED_BYTES = 8192
# What a reader is told who asks to read again an upload that no reading has read.
NOTHING_KEPT = (
    "infonium keeps nothing of {name} to read again, since no reading of it succeeded;"
    " upload the file again"
)

logger = logging.getLogger(__name__)


class NothingToReadAgain(Exception):
    # An upload is in the library, but no file of it is, since no reading of it succeeded.
    pass


class LinkImport(BaseModel):
    url: HttpUrl

    def origin(self) -> Link:
        return Link(url=urldefrag(str(self.url)).url)


class Source(BaseModel):
    # The bytes of a source on disk, what kind of bytes they are, and what they go by: the
    # address they were fetched from, or the name of the file that was uploaded.
    file: Path
    media_type: MediaType
    reference: str


class Engines(BaseModel):
    # Where the programs and services that read sources are found: the browser renders a web
    # page that scripts build, and the speaker engine tells a recording's voices apart.
    figure_languages: str | None = None
    pdf: Path
    recogniser: speech.Recogniser
    browser: Path
    speakers: Path


class PageCopy(BaseModel):
    # A copy of a page read from an address: its file, the address that served it, and what
    # the extractor found in it.
    file: Path
    served: str
    text: webpage.PageText

    @cached_property
    def words(self) -> int:
        return word_count(self.text.blocks)


class Readout(BaseModel):
    # What reading a source gives: its text, and the file kept for a reader to show beside
    # the text, which for a recording is not the file that came in.
    extractor: str
    extracted: Extracted
    file: Path
    media_type: MediaType
    published: date | None = None


class SpokenReadout(Readout):
    # What reading a recording gives, with what is told of it beside it.
    announcement: Announcement


def media_type_of(file: Path, declared: str) -> str:
    with file.open("rb") as content:
        return media_type_of_opening(content.read(SORTED_BYTES), declared)


def media_type_of_opening(opening: bytes, declared: str) -> str:
    # What a file is, told by its first bytes, as many as SORTED_BYTES or all it holds. Only
    # the bytes themselves tell it: a name or a server may call anything a recording, and a
    # program that plays one would then follow whatever the file says. A web page is the one
    # kind bytes cannot tell: a file is one when it is declared one, or when nothing is declared
    # and it opens like one.
    recognised = filetype.guess(opening)
    if recognised is not None:
        return str(recognised.mime)
    named = declared_media_type(declared)
    begins = opening[:OPENING_BYTES].lstrip().lower()
    is_page = named in PAGE_MEDIA_TYPES or (
        named == UNKNOWN_MEDIA_TYPE and begins.startswith(PAGE_OPENINGS)
    )
    return HTML_MEDIA_TYPE if is_page else UNKNOWN_MEDIA_TYPE


@contextmanager
def answered(url: str) -> Iterator[httpx.Response]:
    # What an address answers, its body still to be read, where it answers with what was asked
    # for. Every connection, that of each redirect among them, is made by egress's judgment; an
    # address that leads off the public internet is refused as the address the reader gave. A
    # reader other than the admin is told that and a connection that was not made alike, and of
    # any other failure of the fetch, that it failed, while the body is read as well.
    try:
        with (
            httpx.Client(transport=egress.public_transport(), trust_env=False) as client,
            client.stream(
                "GET",
                url,
                follow_redirects=True,
                timeout=FETCH_TIMEOUT_SECONDS,
                headers={"User-Agent": USER_AGENT},
            ) as response,
        ):
            if not response.is_success:
                raise UnreadableSource(error_status(str(response.url), response.status_code))
            if guard.is_guarded(response.headers):
                raise UnreadableSource(turned_away(url))
            yield response
    except egress.NotPublicAddress as refused:
        said = NOT_PUBLIC_SOURCE.format(source=url)
        raise UnreadableSource(said, UNREACHABLE.format(source=url)) from refused
    except UNCONNECTED as failure:
        raise UnreadableSource(error_text(failure), UNREACHABLE.format(source=url)) from failure
    except (httpx.HTTPError, httpx.InvalidURL) as failure:
        raise UnreadableSource(error_text(failure), UNFETCHED.format(source=url)) from failure


def served_address(response: httpx.Response) -> str:
    # The address that served an answer, after the redirects that led there.
    return str(response.url.copy_with(fragment=None))


def fetched(url: str, directory: Path) -> Source:
    file = directory / FETCHED_FILE
    began = time.monotonic()
    with answered(url) as response:
        with file.open("wb") as kept:
            # Bytes are taken as they arrive, so that a source that only trickles is still
            # held to the time a fetch may take.
            for chunk in response.iter_bytes():
                kept.write(chunk)
                if kept.tell() > FETCH_LIMIT_BYTES:
                    raise UnreadableSource(OVERSIZE_SOURCE.format(source=url))
                if time.monotonic() - began > FETCH_LIMIT_SECONDS:
                    raise UnreadableSource(OVERDUE_SOURCE.format(source=url))
        declared = response.headers.get(CONTENT_TYPE, UNDECLARED)
        reference = served_address(response)
    return Source(file=file, media_type=media_type_of(file, declared), reference=reference)


def uploaded(file: Path, name: str) -> Source:
    declared = mimetypes.guess_type(name)[0] or UNDECLARED
    return Source(file=file, media_type=media_type_of(file, declared), reference=name)


def spoken_readout(
    extractor: str, announcement: Announcement, transcript: Transcript, kept: recording.KeptSound
) -> SpokenReadout:
    blocks = transcript_blocks(transcript)
    if not blocks:
        raise UnreadableSource(f"no speech in {announcement.title}")
    sound = kept.coded()
    return SpokenReadout(
        extractor=extractor,
        extracted=Extracted(title=announcement.title, blocks=blocks),
        file=sound.file,
        media_type=sound.media_type,
        announcement=announcement,
    )


def recognised_readout(
    announcement: Announcement, audio: recording.AudioTrack, directory: Path, engines: Engines
) -> SpokenReadout:
    # The words are recognised in the heard sound, apart for each speaker's turn, while the
    # sound is coded for keeping. The sound that is kept keeps its timeline, so their times are
    # times of the recording a reader plays. A coding that failed while the voices were heard
    # fails the reading before the words are recognised.
    with recording.kept_meanwhile(audio, directory) as kept:
        turns = speaker_turns(heard_turns(audio, engines.speakers))
        kept.raise_failure()
        changes = [turn.start for turn in turns[1:]]
        transcript = speech.transcribe(audio, engines.recogniser, changes)
        return spoken_readout(
            speech.EXTRACTOR, announcement, with_speakers(transcript, turns), kept
        )


def media_page_readout(url: str, directory: Path, engines: Engines) -> SpokenReadout:
    match media.fetch_media(url, directory):
        case media.CaptionedMedia(announcement=announcement, audio=audio, transcript=transcript):
            with recording.kept_meanwhile(audio, directory) as kept:
                turns = speaker_turns(heard_turns(audio, engines.speakers))
                return spoken_readout(
                    captions.EXTRACTOR, announcement, with_speakers(transcript, turns), kept
                )
        case media.UncaptionedMedia(announcement=announcement, audio=audio):
            return recognised_readout(announcement, audio, directory, engines)


def checked_text(
    asked: str, content: bytes, served: str, *, fast: bool = False
) -> webpage.PageText:
    # The text of a page read from an address, which is first asked whether it is the page
    # asked for or one that a guard answered with in its place.
    text = webpage.page_text(content, served, fast=fast)
    words = word_count(text.blocks)
    if guard.is_check_page(
        guard.ServedPage(asked=asked, served=served, content=content, words=words)
    ):
        raise UnreadableSource(turned_away(asked))
    return text


def page_copy(asked: str, file: Path, served: str) -> PageCopy:
    return PageCopy(file=file, served=served, text=checked_text(asked, file.read_bytes(), served))


def with_pictures(extracted: Extracted, page: str, directory: Path) -> Extracted:
    # The pictures of a page's figures are asked for as the page was, by the same user agent
    # and after as long a silence of their server.
    return webpictures.with_pictures(extracted, page, directory, USER_AGENT, FETCH_TIMEOUT_SECONDS)


def copy_readout(copy: PageCopy, directory: Path) -> Readout:
    return Readout(
        extractor=webpage.EXTRACTOR,
        extracted=with_pictures(
            webpage.extracted_text(copy.text, copy.served), copy.served, directory
        ),
        file=copy.file,
        published=copy.text.published,
        media_type=HTML_MEDIA_TYPE,
    )


def page_readout(url: str, source: Source, directory: Path, engines: Engines) -> Readout:
    # A page that holds little text may be one that its scripts build, and is rendered in a
    # browser and read again. What a rendering reads is kept when it holds more. A check that
    # the site answers the browser with is a rendering that failed, as an error status is.
    # Where changes of this machine's network broke off the attempt that was kept, what is read
    # may be only part of the page, which is logged; where nothing is left to read, those
    # changes are the reason.
    plain = page_copy(url, source.file, source.reference)
    if plain.words >= LITTLE_TEXT_WORDS:
        return copy_readout(plain, directory)
    try:
        rendered = browser.rendered_page(source.reference, directory, engines.browser)
        if len(rendered.broken_off) > 1:
            logger.info(
                "rendering %s took %d attempts, %d of them broken off by changes of this "
                "machine's network",
                source.reference,
                len(rendered.broken_off),
                sum(rendered.broken_off),
            )
        built = page_copy(url, rendered.file, rendered.address)
    except UnreadableSource as failure:
        if not plain.text.blocks:
            raise
        logger.warning(
            "rendering %s failed: %s; its plain reading is kept", source.reference, failure
        )
        return copy_readout(plain, directory)
    kept = built if built.words > plain.words else plain
    if rendered.broken_off_by_network:
        if not kept.text.blocks:
            raise UnreadableSource(BROKEN_OFF_SOURCE.format(source=source.reference))
        logger.warning(
            "rendering %s was broken off by changes of this machine's network; its reading may "
            "hold only part of the page",
            source.reference,
        )
    return copy_readout(kept, directory)


def link_readout(
    url: str, directory: Path, engines: Engines, on_arrival: Callable[[Source], None]
) -> Readout:
    # A file fetched from the address is handed to on_arrival before it is read; the recording
    # a media page leads to is not.
    if media.is_media_page(url):
        return media_page_readout(url, directory, engines)
    source = fetched(url, directory)
    on_arrival(source)
    # An address may lead on to a media page, as a short link does.
    if media.is_media_page(source.reference):
        return media_page_readout(source.reference, directory, engines)
    if source.media_type == HTML_MEDIA_TYPE:
        return page_readout(url, source, directory, engines)
    return readout_of(source, directory, engines)


def title_of(reference: str) -> str:
    # What a source with no title of its own goes by: the last name in its address or its
    # file name, without the suffix.
    return PurePosixPath(urlsplit(reference).path).stem or reference


def readout_of(source: Source, directory: Path, engines: Engines) -> Readout:
    if source.media_type == HTML_MEDIA_TYPE:
        return Readout(
            extractor=webpage.EXTRACTOR,
            extracted=with_pictures(
                webpage.extract_page(source.file.read_bytes(), source.reference),
                source.reference,
                directory,
            ),
            file=source.file,
            media_type=source.media_type,
        )
    if source.media_type == PDF_MEDIA_TYPE:
        return Readout(
            extractor=pdf.EXTRACTOR,
            extracted=pdf.extract_pdf(
                source.file,
                title_of(source.reference),
                engines.pdf,
                directory,
                engines.figure_languages,
            ),
            file=source.file,
            media_type=source.media_type,
        )
    if is_recording(source.media_type):
        title = recording.own_title(source.file) or title_of(source.reference)
        return recognised_readout(
            Announcement(title=title, channel="", description=""),
            recording.audio_track(source.file, directory),
            directory,
            engines,
        )
    raise UnreadableSource(f"infonium cannot read {source.reference}: {source.media_type}")


def pictured_blocks(extracted: Extracted, staged: dict[Path, StagedPicture]) -> list[Block]:
    # The blocks a reading extracted, each figure it found a picture for carrying that picture
    # as the library keeps it, by the file the picture was staged from.
    blocks = list(extracted.blocks)
    for picture in extracted.pictures:
        kept = KeptPicture(
            name=staged[picture.file].name,
            media_type=picture.media_type,
            width=picture.width,
            height=picture.height,
        )
        blocks[picture.block] = blocks[picture.block].model_copy(update={"picture": kept})
    return blocks


def told_of(transaction: OwnerTransaction, origin: Origin, told: Announcement) -> Announcement:
    # What is told of a recording, with what the subscription that brought it tells besides: a
    # recording's own file tells no more than its title, and often not that.
    match origin:
        case Subscribed(url=url, called=called, subscription=subscription):
            # Of several postings at one address, the one that brought the recording goes first.
            announced = Subscriptions(transaction).announcements(subscription, url)
            listed = sorted(announced, key=lambda each: each.title != called)
            return Announcement(
                title=called,
                channel=told.channel or next((each.channel for each in listed), ""),
                description=told.description or next((each.description for each in listed), ""),
            )
        case _:
            return told


class Intake:
    # Reads the sources of a library's items into documents, a few at a time and off the
    # thread that asks. An item read in has its speakers named by the namer, and its flash
    # written by the queue of flashes where its owner has that done for what subscriptions bring.
    def __init__(
        self,
        store: LibraryStore,
        readers: int,
        engines: Engines,
        namer: Namer,
        flashes: FlashQueue,
        recognition: Recognition,
    ) -> None:
        self.store = store
        self.engines = engines
        self.namer = namer
        self.flashes = flashes
        self.recognition = recognition
        self.pool = ThreadPoolExecutor(max_workers=readers, thread_name_prefix="reader")
        self.stopped = Event()
        self.dates = Thread(
            target=backfill_publications, args=(store, self.stopped), name="publication"
        )
        # A change to an item's reading, to the waiting copy of its upload, and to the files kept
        # of sources as they arrived, is made by one thread at a time. So an item that is being
        # read is not taken for reading a second time, a copy is not taken away from under a
        # reading, and a file is not taken away while a reading or a document comes to name it.
        self.turn = Lock()

    @contextmanager
    def quiesced(self) -> Iterator[None]:
        # While it is held, no reading begins or ends, and no file kept of a source or a waiting
        # copy is taken away or comes to be named: the turn, taken by a thread that holds nothing
        # of the intake's.
        with self.turn:
            yield

    def begin_address(self, owner: str, origin: Link | Subscribed) -> Item:
        # A reading of what an address leads to: one a reader gave, or one a posting of a
        # subscription named. The item is told by its address alone, so the same address is the
        # same item whichever way it came, and takes the origin of the reading begun last.
        item_id = item_identity(owner, origin.url)
        with self.turn:
            underway = self.underway(owner, item_id)
            item = underway[0] if underway else self.started(owner, item_id, origin)
        if not underway:
            self.read_in_background(owner, item_id)
        return item

    def begin_upload(self, owner: str, name: str, arrived: Path) -> Item:
        return self.begin_waiting(
            owner, self.store.upload_identity(owner, arrived), Upload(name=name), arrived
        )

    def begin_again(self, owner: str, item_id: str) -> Item:
        # Reading again can only change an existing item. Take the same turn as deletion
        # before looking it up, and never go through the path that admits a new item.
        with self.turn, self.store.write_transaction(owner) as transaction:
            library = Library(transaction)
            item = library.item(item_id)
            if is_underway(item.reading):
                return item
            started = item_with(item, reading_started(item.reading))
            if isinstance(item.origin, Upload):
                if not isinstance(item.reading, Read):
                    raise NothingToReadAgain(NOTHING_KEPT.format(name=item.origin.name))
                kept = library.kept_source(item_id)
                content = self.store.snapshot(kept.snapshot).open("rb")
            else:
                library.keep_item(started)
                content = None

        if content is not None:
            # The open file survives deletion. Make the copy outside the turn, then check
            # that it still belongs to this upload, even if the same bytes arrived again.
            with content:
                arrived = self.store.staged(content)
            try:
                with self.turn, self.store.write_transaction(owner) as transaction:
                    library = Library(transaction)
                    current = library.item(item_id)
                    if current.added != item.added:
                        raise missing_item(item_id)
                    if is_underway(current.reading):
                        return current
                    if current != item or library.kept_source(item_id) != kept:
                        raise missing_item(item_id)
                    library.keep_item(started)
                    # A refused write leaves only the staged file to clean up. A failed
                    # move rolls the change to the reading back with this transaction.
                    arrived.replace(self.store.upload(item_id))
            finally:
                arrived.unlink(missing_ok=True)
        self.read_in_background(owner, item_id)
        return started

    def begin_waiting(self, owner: str, item_id: str, origin: Upload, arrived: Path) -> Item:
        # A reading of a file that has arrived; where one of the item is under way already, that
        # one goes on, and the file is not wanted.
        with self.turn:
            underway = self.underway(owner, item_id)
            if underway:
                arrived.unlink()
                item = underway[0]
            else:
                arrived.replace(self.store.upload(item_id))
                item = self.started(owner, item_id, origin)
        if not underway:
            # The reading starts whether or not the file is kept as it arrived. The item is
            # answered as keeping the file left it, read before its reading can begin.
            try:
                self.keep_arrival(owner, item_id, uploaded(self.store.upload(item_id), origin.name))
                with self.store.library(owner) as library:
                    item = library.item(item_id)
            finally:
                self.read_in_background(owner, item_id)
        return item

    def keep_arrival(self, owner: str, item_id: str, source: Source) -> None:
        # The source of an item that holds no document yet, where a reader can be shown it as it
        # is, is kept as it arrived while it is read, in place of one kept before. A reading of
        # an item that holds a document, or one that ended meanwhile, keeps nothing.
        if source.media_type not in SHOWN_AS_ARRIVED or not self.is_first(owner, item_id):
            return
        staged = self.store.staged_snapshot(source.file)
        arrival = KeptSource(snapshot=staged.name, media_type=source.media_type)
        with self.turn:
            with self.store.library(owner) as library:
                item = library.item(item_id)
                first = isinstance(item.reading.attempt, FirstUnderway)
                if first:
                    self.store.keep_snapshot(staged)
                    library.keep_item(item_with(item, reading_arrived(item.reading, arrival)))
            if first:
                self.drop_arrival(item.reading, [arrival.snapshot])
            else:
                staged.file.unlink()

    def is_first(self, owner: str, item_id: str) -> bool:
        # Whether a reading of an item that holds no document yet is under way.
        with self.store.library(owner) as library:
            return isinstance(library.item(item_id).reading.attempt, FirstUnderway)

    def drop_arrival(self, earlier: Reading, kept: list[str]) -> None:
        # The file a reading kept of its source as it arrived is released once a change of the
        # reading keeps it no longer.
        for arrival in arrival_of(earlier):
            if arrival.snapshot not in kept:
                self.store.release_arrival(arrival)

    def underway(self, owner: str, item_id: str) -> list[Item]:
        # The item when a reading of it is under way, and nothing otherwise.
        with self.store.library(owner) as library:
            return [item for item in library.sought(item_id) if is_underway(item.reading)]

    def started(self, owner: str, item_id: str, origin: Origin) -> Item:
        with self.store.library(owner) as library:
            return library.start_item(item_id, origin)

    def resume(self) -> None:
        # What the service's last stopping left: work in progress goes, readings that were
        # under way wait their turn again, and no other upload is kept waiting.
        self.recognition.resume()
        self.store.clear_work()
        underway = self.store.underway()
        self.store.clear_uploads({reading.item_id for reading in underway})
        for reading in underway:
            self.read_in_background(reading.owner, reading.item_id)
        self.dates.start()

    def close(self) -> None:
        self.stopped.set()
        if self.dates.is_alive():
            self.dates.join()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.recognition.close()

    def read_in_background(self, owner: str, item_id: str) -> None:
        finished = self.pool.submit(self.read, owner, item_id)
        finished.add_done_callback(partial(self.record, owner, item_id))

    def read(self, owner: str, item_id: str) -> None:
        item = self.changed(owner, item_id, reading_begun)
        if not is_underway(item.reading):
            return
        # The files a reading stages in the work directory are kept from there, or go once it
        # ends, though it fail.
        staged: list[Path] = []
        try:
            with TemporaryDirectory(dir=self.store.work) as directory:
                match item.origin:
                    case Link(url=url) | Subscribed(url=url):
                        readout = link_readout(
                            url,
                            Path(directory),
                            self.engines,
                            partial(self.keep_arrival, owner, item_id),
                        )
                    case Upload(name=name):
                        # An upload is kept as it arrived when its reading was asked for; this
                        # is for a reading begun again after the service stopped before that.
                        source = uploaded(self.store.upload(item_id), name)
                        if not arrival_of(item.reading):
                            self.keep_arrival(owner, item_id, source)
                        readout = readout_of(source, Path(directory), self.engines)
                snapshot = self.store.staged_snapshot(readout.file)
                staged.append(snapshot.file)
                # The pictures are staged while the reading's folder holds them, a file once
                # however many figures it is the picture of.
                pictures: dict[Path, StagedPicture] = {}
                for file in dict.fromkeys(picture.file for picture in readout.extracted.pictures):
                    pictures[file] = self.store.staged_picture(file)
                    staged.append(pictures[file].file)
            document = document_of(
                item_id=item.id,
                extractor=readout.extractor,
                snapshot=snapshot.name,
                media_type=readout.media_type,
                blocks=pictured_blocks(readout.extracted, pictures),
            )
            # A reading that gives a document the library keeps already leaves that document and
            # its file as they are, and keeps no other file beside it; of its pictures, it keeps
            # those it gives the document's figures that have none.
            candidate = possible_collection(document)
            awaited: list[AwaitedNaming] = []
            flash_asked = False
            with self.turn:
                with self.store.transaction(owner) as transaction:
                    library = Library(transaction)
                    current = library.item(item_id)
                    # An item that a subscription brought goes by what its posting is called,
                    # which is what the reader saw listed; any other by its source's own title.
                    title = (
                        current.origin.called
                        if isinstance(current.origin, Subscribed)
                        else readout.extracted.title
                    )
                    settled = reading_settled(current.reading, title, document.id)
                    new_document = library.keep_document(document, datetime.now(UTC))
                    if readout.media_type == HTML_MEDIA_TYPE and not isinstance(
                        current.origin, Upload
                    ):
                        library.note_publication(document.id, readout.published)
                    if new_document:
                        self.store.keep_snapshot(snapshot)
                    else:
                        held = library.owned_document(document.id)
                        if held.archive_url and held.snapshot == snapshot.name:
                            self.store.keep_snapshot(snapshot)
                            library.record_release(held, None)
                    given = set() if new_document else library.give_pictures(document)
                    for picture in pictures.values():
                        if new_document or picture.name in given:
                            self.store.keep_picture(picture)
                    if isinstance(readout, SpokenReadout):
                        told = told_of(transaction, current.origin, readout.announcement)
                        GivenNames(transaction).carry(item.id, document.id)
                        awaited = self.namer.awaited(transaction, document.id, told)
                    library.keep_item(item_with(current, settled))
                    pdf_job = (
                        self.recognition.enqueue(transaction, document.id) if candidate else None
                    )
                    flash_asked = self.flashes.read_in(transaction, item_with(current, settled))
                self.drop_upload(current)
                self.drop_arrival(current.reading, [snapshot.name] if new_document else [])
            if pdf_job is not None:
                self.recognition.begin(owner, document.id, pdf_job)
            for naming in awaited:
                self.namer.begin(owner, naming)
            if flash_asked:
                self.flashes.wake()
        finally:
            for file in staged:
                file.unlink(missing_ok=True)

    def record(self, owner: str, item_id: str, finished: Future[None]) -> None:
        error = None if finished.cancelled() else finished.exception()
        if error is not None:
            logger.error("reading item %s failed", item_id, exc_info=error)
            self.changed(owner, item_id, partial(reading_failed, reason=kept_reason(error, owner)))

    def changed(self, owner: str, item_id: str, change: Callable[[Reading], Reading]) -> Item:
        # Puts an item's reading through one change. A reading that ends with it has no more
        # use for the waiting copy of its upload.
        with self.turn:
            with self.store.library(owner) as library:
                item = library.item(item_id)
                changed = item_with(item, change(item.reading))
                library.keep_item(changed)
            if not is_underway(changed.reading):
                self.drop_upload(changed)
            self.drop_arrival(
                item.reading, [arrival.snapshot for arrival in arrival_of(changed.reading)]
            )
        return changed

    def drop_upload(self, item: Item) -> None:
        if isinstance(item.origin, Upload):
            self.store.upload(item.id).unlink()
