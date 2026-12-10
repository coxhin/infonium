import os
import re
import signal
import subprocess
import sys
import time
import traceback
import urllib.request
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from typing import Annotated, Any, Final, Literal
from urllib.parse import SplitResult, parse_qs, urlsplit

import psutil
from pydantic import BaseModel, Field, TypeAdapter
from yt_dlp import YoutubeDL
from yt_dlp.extractor import get_info_extractor
from yt_dlp.networking import Request, RequestDirector, RequestHandler, Response

# yt-dlp ships no types of its urllib handler.
from yt_dlp.networking._urllib import UrllibRH  # type: ignore[import-not-found]
from yt_dlp.networking.exceptions import RequestError

from infonium import lineage
from infonium.announcement import AnnouncedText, Announcement
from infonium.captions import (
    CaptionFormat,
    CaptionPart,
    caption_fragments,
    caption_utterances,
    fragmented_parts,
    json3_parts,
    vtt_parts,
)
from infonium.document import (
    NOT_PUBLIC_SOURCE,
    OVERDUE_SOURCE,
    OVERSIZE_SOURCE,
    UNFETCHED,
    UNREACHABLE,
    Tagged,
    ToldFailure,
    UnreadableSource,
    error_text,
)
from infonium.egress import LOOPBACK, PROXY_SCHEME, PublicProxy, Refusal, RefusalKind
from infonium.recording import (
    AAC,
    PROTOCOL_WHITELIST,
    AudioTrack,
    audio_length,
    audio_track,
)
from infonium.transcript import Transcript

# yt-dlp also reads recordings out of news sites and blogs, whose pages are articles first,
# so its whole list of sites cannot tell a media page from an article. These are its
# extractors for sites whose pages are recordings, or lists of recordings; an address is a
# media page when one of them claims it, and only they are let read one.
MEDIA_SITES = (
    "Youtube",
    "YoutubeYtBe",
    "YoutubeTab",
    "BiliBili",
    "BilibiliSpaceVideo",
    "BilibiliCollectionList",
    "BilibiliSeriesList",
    "BilibiliFavoritesList",
    "BilibiliPlaylist",
    "Vimeo",
    "TedTalk",
    "TedPlaylist",
    "TedSeries",
    "ApplePodcasts",
    "Soundcloud",
    "SoundcloudSet",
    "SoundcloudUser",
)
# Of those, the extractors whose pages list recordings, of a channel, a playlist or a series,
# where the others' pages are each one recording.
MEDIA_LISTS = (
    "YoutubeTab",
    "BilibiliSpaceVideo",
    "BilibiliCollectionList",
    "BilibiliSeriesList",
    "BilibiliFavoritesList",
    "BilibiliPlaylist",
    "TedPlaylist",
    "TedSeries",
    "SoundcloudSet",
    "SoundcloudUser",
)

# The bounds of the fetch of a media page. A recording may run this long, which lets a
# podcast of three hours through with room to spare.
SECONDS_PER_HOUR = 3600
LONGEST_RECORDING_SECONDS = 4.0 * SECONDS_PER_HOUR
# The longest silence a site is allowed, how often a request that broke off is made again,
# the longest the fetch may take in all, and the most the recording and its caption track,
# in one file or in the fragments of a stream, may hold. The slowest site seen sent 120 KiB a
# second, at which three hours of sound take twenty-four minutes. The sizes count what a
# compressed answer holds once it is inflated: yt-dlp reads with requests, which inflates an
# answer piece by piece as it is read, where the standard library's handler inflates it
# whole before any of it is counted.
SILENCE_LIMIT_SECONDS = 20
REQUEST_RETRIES = 3
MEDIA_FETCH_LIMIT_SECONDS = 3600.0
RECORDING_LIMIT_BYTES = 2 * 1024**3
# A caption track is bounded by its bytes. A recording of the longest length that is fetched
# has, in YouTube's automatic captions as YouTube writes them, a track of 4.9 MB, and the
# bound is about twice that. A track of a real layout within the bound is read in about two
# thirds of the fetcher's memory or less. A track made of very many very short parts can
# still need more memory than the fetcher has, and the fetch then ends without a report.
CAPTION_LIMIT_BYTES = 10 * 1024**2
DOWNLOADED_BYTES = "downloaded_bytes"

# yt-dlp waits on a host for the bytes it has asked for, however slowly they come, so no
# check from inside it holds a fetch to a time. A media page is therefore fetched by a
# process of its own, this module run as a program, which is ended at the limit together
# with whatever it has started. It leaves the recording in the folder it is given, and a
# report of the fetch beside it. Python is told the module by the name in its specification:
# run as a program, the module calls itself "__main__".
# The fetcher is given the address of the page and the folder. It is to be started as the
# leader of a session of its own, with a pipe for its standard input that the process which
# starts it holds open and writes nothing to: when the pipe closes, the fetcher ends the
# group it leads. Started with a standard input that is at its end, it ends at once.
FETCHER = [sys.executable, lineage.RUN_AS_MODULE, __spec__.name]
# The fetcher takes, of infonium's environment, the PATH, on which yt-dlp finds ffmpeg, the
# locale, and yt-dlp's own settings, such as YTDLP_NO_PLUGINS; the ffmpeg it starts is given the
# same. It takes no proxy: yt-dlp connects through egress's alone. Driven as here, yt-dlp reads
# no configuration file, and its cache is a folder of the fetch.
FETCHER_TAKES = re.compile("|".join((lineage.SEARCH_PATH, lineage.LOCALE, lineage.YTDLP_SETTINGS)))
FETCH_REPORT_FILE = "fetch.json"
# How long the process that started the fetcher lets pass between two looks at whether it
# has ended.
FETCHER_WATCH_SECONDS = 0.05
# The most data the fetcher, and each program it starts, may hold in memory: yt-dlp reads a
# page and the manifest of a streamed recording whole, however much a host sends for one.
# Fetching from YouTube and TED the fetcher holds 70 MiB of data and yt-dlp's ffmpeg 46 MiB.
# The bound is on data, not on address space, of which a program reserves many times what
# it uses: 72 MiB for each thread it starts, and a JavaScript runtime, which yt-dlp starts
# for YouTube where one is installed, a gigabyte.
FETCHER_MEMORY_BYTES = 512 * 1024**2
# Memory the fetcher holds from its start and gives up first when a fetch fails: one that
# ran out of memory in small pieces that it still holds has none left to report the ending.
REPORT_ROOM_BYTES = 4 * 1024**2

# yt-dlp connects through a proxy of egress's in its own process, which serves that process
# alone, and to which it hands each host by its name (socks5h): the proxy looks the name up once
# and connects only to a public address, for the page, the site's API, the recording, its
# fragments and captions, and each redirect among them. A request is sent only by a scheme that
# yt-dlp's handlers send through a proxy, of those the formats that are fetched use. A request
# yt-dlp would send through a proxy of its own choosing, as its bypass of a region's block names
# one in a header, goes through egress's instead.
HELD_PROXY = PROXY_SCHEME + "h://{host}:{port}"
HELD_SCHEMES = frozenset({"http", "https", "data"})
REQUEST_PROXY_HEADER = "Ytdl-Request-Proxy"
UNHELD_SCHEME = "yt-dlp was led to an address by {scheme}, which infonium does not fetch"
UNHELD_REQUEST = "yt-dlp made a request of urllib's own, which infonium does not send"
# The hold was proven with yt-dlp's requests handler, which yt-dlp sends a request by before
# its urllib handler, and which a yt-dlp installed without it lacks: such a yt-dlp is not run.
# Where the requests handler fails, yt-dlp hands the request on to its urllib handler, which
# opens ftp and file addresses itself, around the proxy, as a redirect may lead it to: it is
# run without the handlers of urllib's own that open them.
REQUESTS_HANDLER = "Requests"
NO_REQUESTS_HANDLER = (
    "yt-dlp lacks its requests handler, through which infonium holds its connections to public"
    " addresses"
)
UNHELD_HANDLERS = (urllib.request.FTPHandler, urllib.request.FileHandler)
# What a reader is told of a page whose fetch failed where the proxy did not connect yt-dlp to
# a host: a host off the public internet as the address the reader gave leading there, any
# other by the host and why no connection was made to it; a reader other than the admin, each
# as an address that could not be reached.
UNREACHED_HOST = (
    "{source} could not be fetched: {host} could not be reached on port {port} ({reason})"
)
# How often the proxy looks whether it is to stop.
PROXY_WATCH_SECONDS = 0.05
# Every download is made by yt-dlp's own downloaders, which send their requests as yt-dlp does. A
# stream that they cannot read is handed to ffmpeg, which connects around the proxy, so it is
# held to the files of this machine and fails instead. And a format is chosen only from those
# that yt-dlp's own downloaders fetch: rtmpdump would fetch a stream of RTMP around the proxy.
NATIVE_DOWNLOADS = {"default": "native"}
FFMPEG_HELD = {"ffmpeg_i": [PROTOCOL_WHITELIST, "file,crypto,data"]}
NATIVE_PROTOCOLS = "^(?:https?|m3u8_native|m3u8|http_dash_segments|http_dash_segments_generator)$"
# A format without a picture before any with one, of those with a picture the smallest, and
# sound in the coding that is heard as it comes before other sound: only the sound is kept.
SOUND_FORMATS = f"bestaudio[protocol~='{NATIVE_PROTOCOLS}']/best[protocol~='{NATIVE_PROTOCOLS}']"
FORMAT_ORDER = ["+res", f"acodec:{AAC}"]
DOWNLOAD_NAME = "download.%(ext)s"
CACHE_FOLDER = "cache"
# The recordings of a list are named, not fetched, and one of them is enough to know a list.
LISTED_NOT_FOLLOWED: Final = "in_playlist"
ENTRIES_READ = 1
ENTRIES = "entries"
# What yt-dlp reports is shown to the reader, so it carries no codes that colour a terminal.
UNCOLOURED: Final = "never"

# yt-dlp marks with this the automatic captions of the words as they were spoken; the other
# automatic tracks are translations of them by machine.
ORIGINAL_CAPTIONS = "-orig"
# A language is named by its primary language and then, after one of these marks, by what
# narrows it down: a script or a region.
LANGUAGE_NARROWING = re.compile(r"[-_]")
# The caption channels of a broadcast (CC1, DTVCC1 and the like) were typed while it was on
# air, and run seconds behind the words.
BROADCAST_CHANNEL = re.compile(r"\b(?:DTV)?CC\d+$")
# A caption track cut into the fragments of a stream.
FRAGMENTED = "m3u8_native"


class CaptionFile(BaseModel):
    # One form in which a site serves a caption track, as yt-dlp names its parts.
    ext: str
    url: str
    name: str | None = None
    protocol: str | None = None


class MediaPage(BaseModel):
    # What yt-dlp reports of the recording on a media page, under yt-dlp's names. What a
    # recording belongs to is a channel of one site, a series of another, and on others only who
    # uploaded it.
    title: str
    description: AnnouncedText = ""
    channel: AnnouncedText = ""
    series: AnnouncedText = ""
    uploader: AnnouncedText = ""
    language: str | None = None
    duration: float | None = None
    is_live: bool | None = None
    subtitles: dict[str, list[CaptionFile]] = {}
    automatic_captions: dict[str, list[CaptionFile]] = {}


class DownloadedFile(BaseModel):
    filepath: Path


class Download(BaseModel):
    requested_downloads: list[DownloadedFile]


class FetchReportKind(StrEnum):
    COMPLETED = "completed"
    ABORTED = "aborted"


class CompletedFetch(Tagged):
    # What the fetch of a media page brings: what is told of its recording, the parts of its
    # captions, and the file its recording was downloaded to.
    kind: Literal[FetchReportKind.COMPLETED] = FetchReportKind.COMPLETED
    announcement: Announcement
    parts: list[CaptionPart]
    recording: Path


class AbortedFetch(Tagged):
    # Why a media page was not fetched, in the words of what ended the fetch: a site or a
    # rule of this module that refused the page, or a fault; and what a reader other than the
    # admin is told of it.
    kind: Literal[FetchReportKind.ABORTED] = FetchReportKind.ABORTED
    reason: str
    shared: str


# What the fetcher tells the process that started it of how the fetch ended.
FetchReport = Annotated[CompletedFetch | AbortedFetch, Field(discriminator="kind")]
FETCH_REPORT = TypeAdapter(FetchReport)


class FetchedMediaKind(StrEnum):
    CAPTIONED = "captioned"
    UNCAPTIONED = "uncaptioned"


class CaptionedMedia(Tagged):
    kind: Literal[FetchedMediaKind.CAPTIONED] = FetchedMediaKind.CAPTIONED
    announcement: Announcement
    audio: AudioTrack
    transcript: Transcript


class UncaptionedMedia(Tagged):
    kind: Literal[FetchedMediaKind.UNCAPTIONED] = FetchedMediaKind.UNCAPTIONED
    announcement: Announcement
    audio: AudioTrack


FetchedMedia = Annotated[CaptionedMedia | UncaptionedMedia, Field(discriminator="kind")]


def this_process() -> list[psutil.Process]:
    return [psutil.Process()]


class UnheldRequests(Exception):
    # A yt-dlp whose requests infonium cannot hold to public addresses.
    pass


class HeldUrllibRH(UrllibRH):  # type: ignore[misc]
    # yt-dlp's urllib handler, without the handlers of urllib's own that open ftp and file
    # addresses around the proxy. It keeps the key yt-dlp knows its urllib handler by.
    RH_KEY = UrllibRH.RH_KEY

    def _create_instance(
        self, proxies: Any, cookiejar: Any, legacy_ssl_support: Any = None
    ) -> urllib.request.OpenerDirector:
        built = super()._create_instance(proxies, cookiejar, legacy_ssl_support)
        opener = urllib.request.OpenerDirector()
        for handler in built.handlers:
            if not isinstance(handler, UNHELD_HANDLERS):
                opener.add_handler(handler)
        opener.addheaders = built.addheaders
        return opener


class HeldDownloader(YoutubeDL):
    # yt-dlp with every connection it makes held to public addresses, through a proxy of its
    # own that it starts with it. Its request director is made as it starts, of handlers that
    # the hold holds.
    def __init__(self, options: Mapping[str, Any]) -> None:
        self.proxy = PublicProxy(this_process)
        super().__init__(
            # yt-dlp's stubs type its options as a dictionary of the keys it knows, which one
            # built from another mapping cannot be shown to be.
            {  # type: ignore[arg-type]
                **options,
                "proxy": HELD_PROXY.format(host=LOOPBACK, port=self.proxy.port()),
                "external_downloader": NATIVE_DOWNLOADS,
                "external_downloader_args": FFMPEG_HELD,
            }
        )
        # yt-dlp makes its director as it sends its first request; it is made here instead, so
        # that a yt-dlp whose requests are not held fails as it starts. yt-dlp's stubs do not
        # name it.
        try:
            _ = self._request_director  # type: ignore[attr-defined]
        except UnheldRequests:
            self.proxy.server_close()
            raise
        Thread(target=self.proxy.serve_forever, args=(PROXY_WATCH_SECONDS,), daemon=True).start()

    def build_request_director(
        self, handlers: Collection[RequestHandler], preferences: Collection[Any] | None = None
    ) -> RequestDirector:
        held = [HeldUrllibRH if handler is UrllibRH else handler for handler in handlers]
        # yt-dlp's stubs type the handlers as made, where yt-dlp gives their classes.
        director = super().build_request_director(held, preferences)  # type: ignore[arg-type]
        if REQUESTS_HANDLER not in director.handlers:
            director.close()
            raise UnheldRequests(NO_REQUESTS_HANDLER)
        return director

    def urlopen(self, req: Request | urllib.request.Request | str) -> Response:
        request = Request(req) if isinstance(req, str) else req
        if not isinstance(request, Request):
            raise RequestError(UNHELD_REQUEST)
        scheme = urlsplit(request.url).scheme.casefold()
        if scheme not in HELD_SCHEMES:
            raise RequestError(UNHELD_SCHEME.format(scheme=scheme))
        request.headers.pop(REQUEST_PROXY_HEADER, None)
        request.proxies = {}
        # yt-dlp's stubs still name urllib's request, which yt-dlp has given up for its own.
        return super().urlopen(request)  # type: ignore[arg-type]

    def refused(self) -> Refusal | None:
        # What the proxy refused yt-dlp since it was last asked: a host with an address that is
        # not public before any other, and otherwise the first that no connection was made to.
        refusals = self.proxy.refusals()
        not_public = [refusal for refusal in refusals if refusal.kind == RefusalKind.NOT_PUBLIC]
        return next(iter([*not_public, *refusals]), None)

    def close(self) -> None:
        # The proxy takes no connection more. Those it carries end as either side closes them,
        # or with the process: yt-dlp keeps a connection it may use again open past its close.
        super().close()
        self.proxy.shutdown()
        self.proxy.server_close()


def unreached_host(source: str, refusal: Refusal) -> str:
    return UNREACHED_HOST.format(
        source=source, host=refusal.host, port=refusal.port, reason=refusal.reason
    )


YOUTUBE_PLAYLIST_PARAMETER = "list"


def is_youtube_path_video(url: str) -> bool:
    # yt-dlp's video extractor defers every URL with a list query to the tab extractor.
    # A path can name the video by itself, as /live/ID and /embed/ID do.
    parts = urlsplit(url)
    return youtube_path_video(parts._replace(netloc=parts.hostname or "")) is not None


def youtube_path_video(parts: SplitResult) -> str | None:
    path_only = parts._replace(query="", fragment="").geturl()
    return path_only if get_info_extractor("Youtube").suitable(path_only) else None


def extractor_address(url: str) -> str:
    # yt-dlp matches the host case-sensitively. Keep the original URL for import and look results.
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    user, at, host_and_port = parts.netloc.rpartition("@")
    normalized = host_and_port.lower()
    if normalized != host_and_port:
        parts = parts._replace(netloc=f"{user}{at}{normalized}")
        url = parts.geturl()
    if YOUTUBE_PLAYLIST_PARAMETER in parse_qs(parts.query):
        # The tab extractor cannot dispatch /live/ID or /embed/ID with a list query.
        return youtube_path_video(parts) or url
    return url


def is_media_page(url: str) -> bool:
    address = extractor_address(url)
    return any(get_info_extractor(site).suitable(address) for site in MEDIA_SITES)


def lists_recordings(url: str) -> bool:
    # Whether an address is of a media page that lists recordings, as a channel's does.
    address = extractor_address(url)
    return any(get_info_extractor(site).suitable(address) for site in MEDIA_LISTS)


def tracks_in(tracks: dict[str, list[CaptionFile]], language: str) -> list[list[CaptionFile]]:
    # The tracks in one language, the one named exactly as it first.
    in_language = re.compile(
        rf"{re.escape(LANGUAGE_NARROWING.split(language)[0])}(?:{LANGUAGE_NARROWING.pattern}.*)?",
        re.IGNORECASE,
    )
    named = [name for name in tracks if in_language.fullmatch(name)]
    return [
        tracks[name]
        for name in sorted(named, key=lambda name: name.casefold() != language.casefold())
    ]


def usable_captions(page: MediaPage) -> list[CaptionFile]:
    # The captions that hold the words as they were spoken, the best first: those people
    # made before the automatic ones, and each track in the form that is read most exactly.
    # A page that does not say which language is spoken has none, since any of its tracks
    # may be a translation.
    if page.language is None:
        return []
    originals = {
        name.removesuffix(ORIGINAL_CAPTIONS): files
        for name, files in page.automatic_captions.items()
        if name.endswith(ORIGINAL_CAPTIONS)
    }
    tracks = [*tracks_in(page.subtitles, page.language), *tracks_in(originals, page.language)]
    return [
        file
        for track in tracks
        for form in CaptionFormat
        for file in track
        if file.ext == form and not BROADCAST_CHANNEL.search(file.name or "")
    ]


def hold_to_size(page_url: str, brought: int, limit: int) -> None:
    if brought > limit:
        raise UnreadableSource(OVERSIZE_SOURCE.format(source=page_url))


def downloader_for(url: str, downloads: Path) -> HeldDownloader:
    def hold_recording_to_size(progress: Mapping[str, Any]) -> None:
        # yt-dlp reports how a download goes as it goes, and a report that raises ends it.
        hold_to_size(url, progress.get(DOWNLOADED_BYTES) or 0, RECORDING_LIMIT_BYTES)

    return HeldDownloader(
        {
            "allowed_extractors": [
                re.escape(get_info_extractor(site).IE_NAME) for site in MEDIA_SITES
            ],
            "format": SOUND_FORMATS,
            "format_sort": FORMAT_ORDER,
            "outtmpl": str(downloads / DOWNLOAD_NAME),
            "cachedir": str(downloads / CACHE_FOLDER),
            "noplaylist": True,
            "extract_flat": LISTED_NOT_FOLLOWED,
            "playlistend": ENTRIES_READ,
            "socket_timeout": SILENCE_LIMIT_SECONDS,
            "retries": REQUEST_RETRIES,
            "fragment_retries": REQUEST_RETRIES,
            # A recording with a part missing is not the recording.
            "skip_unavailable_fragments": False,
            "progress_hooks": [hold_recording_to_size],
            "color": {"stderr": UNCOLOURED, "stdout": UNCOLOURED},
            "quiet": True,
            "noprogress": True,
        }
    )


def caption_content(downloader: YoutubeDL, page_url: str, url: str) -> bytes:
    with downloader.urlopen(url) as answer:
        content = answer.read(CAPTION_LIMIT_BYTES + 1)
    hold_to_size(page_url, len(content), CAPTION_LIMIT_BYTES)
    return content


def fetched_parts(downloader: YoutubeDL, page_url: str, file: CaptionFile) -> list[CaptionPart]:
    content = caption_content(downloader, page_url, file.url)
    if file.protocol == FRAGMENTED:
        fragments = caption_fragments(content.decode(), file.url)
        contents: list[bytes] = []
        for fragment in fragments:
            contents.append(caption_content(downloader, page_url, fragment.url))
            hold_to_size(page_url, sum(map(len, contents)), CAPTION_LIMIT_BYTES)
        return fragmented_parts(fragments, contents)
    if file.ext == CaptionFormat.JSON3:
        return json3_parts(content)
    return vtt_parts(content, counts_from=0.0)


def checked_page(found: Mapping[str, Any], url: str) -> MediaPage:
    # What yt-dlp found on a media page, where it is one recording that infonium fetches.
    if ENTRIES in found:
        raise UnreadableSource(f"{url} lists recordings; give the address of one of them")
    page = MediaPage.model_validate(found)
    if page.is_live:
        raise UnreadableSource(f"{url} is still being broadcast and has no recording yet")
    if page.duration is not None and page.duration > LONGEST_RECORDING_SECONDS:
        raise UnreadableSource(
            f"{url} runs {page.duration / SECONDS_PER_HOUR:.1f} hours, and infonium fetches "
            f"recordings of up to {LONGEST_RECORDING_SECONDS / SECONDS_PER_HOUR:g} hours"
        )
    return page


def fetched_page(downloader: YoutubeDL, url: str) -> CompletedFetch:
    found = downloader.extract_info(extractor_address(url), download=False)
    page = checked_page(found, url)
    parts = [
        part for file in usable_captions(page)[:1] for part in fetched_parts(downloader, url, file)
    ]
    download = Download.model_validate(downloader.process_ie_result(found, download=True))
    return CompletedFetch(
        announcement=Announcement(
            title=page.title,
            channel=page.channel or page.series or page.uploader,
            description=page.description,
        ),
        parts=parts,
        recording=download.requested_downloads[0].filepath,
    )


@contextmanager
def told_failures(downloader: HeldDownloader, url: str) -> Iterator[None]:
    # Where yt-dlp was refused a host as one off the public internet, the page led there, and
    # what yt-dlp does with it fails as that, told by the address the reader gave, whatever
    # yt-dlp made of it. Where yt-dlp itself failed and the proxy made no connection to a host,
    # it fails as that host not reached, and why.
    try:
        yield
    except Exception as failure:
        match downloader.refused():
            case Refusal(kind=RefusalKind.NOT_PUBLIC):
                said = NOT_PUBLIC_SOURCE.format(source=url)
            case Refusal() as refusal if not isinstance(failure, UnreadableSource):
                said = unreached_host(url, refusal)
            case _:
                raise
        raise UnreadableSource(said, UNREACHABLE.format(source=url)) from failure


def page_fetch(url: str, downloads: Path) -> CompletedFetch:
    with downloader_for(url, downloads) as downloader, told_failures(downloader, url):
        return fetched_page(downloader, url)


def end_when_abandoned() -> None:
    # The process that started the fetcher holds the other end of its standard input open
    # and writes nothing to it. When that end closes, that process is gone and no longer
    # holds the fetcher to its time, so the fetcher ends the group it leads: itself and
    # whatever it has started.
    os.read(sys.stdin.fileno(), 1)
    os.killpg(os.getpid(), signal.SIGKILL)


def main() -> None:
    # What this module does when it is run as a program: it fetches the page it is given
    # into the folder it is given, and writes the report. An exception does not cross from
    # one process to another, so whatever ends the fetch is reported in the words it would
    # give a reader had it been raised in the starting process, and where it arose is
    # written to standard error, which is that process's own. A fetch in which Python runs
    # out of the memory it is allowed has met a page that holds more than is fetched, and
    # is reported as one.
    lineage.hold_data_to(FETCHER_MEMORY_BYTES)
    room = bytearray(REPORT_ROOM_BYTES)
    url, downloads = sys.argv[1], Path(sys.argv[2])
    Thread(target=end_when_abandoned, daemon=True).start()
    try:
        report: FetchReport = page_fetch(url, downloads)
    except MemoryError:
        del room
        traceback.print_exc()
        outgrown = OVERSIZE_SOURCE.format(source=url)
        report = AbortedFetch(reason=outgrown, shared=outgrown)
    except ToldFailure as ending:
        del room
        traceback.print_exc()
        report = AbortedFetch(reason=error_text(ending), shared=ending.shared)
    except Exception as ending:
        del room
        traceback.print_exc()
        report = AbortedFetch(reason=error_text(ending), shared=UNFETCHED.format(source=url))
    (downloads / FETCH_REPORT_FILE).write_bytes(FETCH_REPORT.dump_json(report))


def reported_fetch(url: str, downloads: Path) -> CompletedFetch:
    # The fetch of a page as the fetcher reports it.
    command = [*FETCHER, url, str(downloads)]
    began = time.monotonic()
    with lineage.started_in_own_session(command, FETCHER_TAKES, {}) as fetcher:
        while fetcher.poll() is None:
            if time.monotonic() - began > MEDIA_FETCH_LIMIT_SECONDS:
                raise UnreadableSource(OVERDUE_SOURCE.format(source=url))
            time.sleep(FETCHER_WATCH_SECONDS)
    # A fetcher that ends with a failing status has written no report.
    if fetcher.returncode != 0:
        raise subprocess.CalledProcessError(fetcher.returncode, command)
    match FETCH_REPORT.validate_json((downloads / FETCH_REPORT_FILE).read_bytes()):
        case CompletedFetch() as fetch:
            return fetch
        case AbortedFetch(reason=reason, shared=shared):
            raise UnreadableSource(reason, shared)


def fetch_media(url: str, directory: Path) -> FetchedMedia:
    with TemporaryDirectory(dir=directory) as downloads:
        fetch = reported_fetch(url, Path(downloads))
        audio = audio_track(fetch.recording, directory)
    utterances = caption_utterances(fetch.parts, audio_length(audio))
    if utterances:
        return CaptionedMedia(
            announcement=fetch.announcement,
            audio=audio,
            transcript=Transcript(utterances=utterances),
        )
    return UncaptionedMedia(announcement=fetch.announcement, audio=audio)


if __name__ == "__main__":
    main()
