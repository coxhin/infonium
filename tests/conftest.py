import shutil
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path

import httpx
import pytest
import sqlalchemy
from fastapi.testclient import TestClient
from hypothesis import settings
from playwright.sync_api import Browser, sync_playwright
from pydantic import SecretStr
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.pool import ConnectionPoolEntry, Pool

from infonium import api, egress, embedding, intake, media, search, speech
from infonium.deletion import TrashSweeper
from infonium.finding.finder import Finder
from infonium.language_model import WireApi
from infonium.library import LibraryStore
from infonium.pdf_recognition import Recognition
from infonium.settings import Settings
from infonium.subscriptions import discovery, fetcher
from infonium.subscriptions.poller import Poller
from tests import pdf_engine_standin
from tests.embedding_standin import (
    EMBEDDING_BASE_URL,
    EMBEDDING_KEY,
    EMBEDDING_MODEL,
    EmbeddingStandin,
    embedding_standin,
)
from tests.feed_sites import (
    LOWERED_DISCOVERY_SECONDS,
    LOWERED_FEED_BYTES,
    LOWERED_FEED_SECONDS,
    LOWERED_PAGE_BYTES,
    LOWERED_PAGE_SECONDS,
    FeedSites,
)
from tests.feed_standin import INTERVAL, FeedStandin
from tests.library_before_digest_styles import DATA_FOLDER
from tests.model_standin import (
    GLM_BASE_URL,
    GLM_KEY,
    MODEL_BASE_URL,
    MODEL_KEY,
    STANDIN_MODEL,
    TRANSLATION_MODEL,
    ModelStandin,
    model_standin,
)
from tests.public_sites import HTTPS_PORT, LOCAL_NAMES, PublicSite, resolver
from tests.service import LOWERED_FETCH_BYTES, LOWERED_FETCH_SECONDS, App, Site, digest_reply
from tests.subscribing import reading_held
from tests.unix_server import unix_server

# The examples of a property run as fast as the extractor and the parsers they call, whose
# first calls load what they keep; a deadline per example would fail them at random.
settings.register_profile("infonium", deadline=None)
settings.load_profile("infonium")

# The programs a marked test needs, found as infonium finds them: Chrome and MinerU by the
# settings, which a variable of the environment may name, and FFmpeg's on the PATH.
APP_SETTINGS = Settings()
MARKED_PROGRAMS = {
    "chrome": (APP_SETTINGS.browser,),
    "ffmpeg": (Path("ffmpeg"), Path("ffprobe")),
    "mineru": (APP_SETTINGS.pdf_engine,),
}
# The variables by which a client of the openai package finds its endpoint, and those that
# would send its connections through a proxy.
MODEL_ADDRESS = {"OPENAI_BASE_URL": MODEL_BASE_URL, "OPENAI_API_KEY": MODEL_KEY}
# So many requests to GLM's endpoint a minute that its pace holds no test back.
UNHURRIED_GLM_REQUESTS = 600_000
PROXY_VARIABLES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)
SETTING_HINT = {
    "chrome": "set INFONIUM_BROWSER or put google-chrome on the PATH",
    "ffmpeg": "put ffmpeg and ffprobe on the PATH",
    "mineru": "set INFONIUM_PDF_ENGINE or put mineru on the PATH",
}
# The names the service gives the threads of its workers. Its stopping leaves the work they have
# under way to end on its own.
SERVICE_WORKERS = (
    "poller",
    "poll-watch",
    "reader",
    "picture",
    "indexer",
    "finder",
    "namer",
    "pdf-recognition",
    "translator",
    "translation-request",
    "trash",
    "flash-writer",
)
# How long that work may go on once the service has stopped and the test has let go of all it
# held.
WORK_END_SECONDS = 30.0


def service_work() -> set[threading.Thread]:
    return {thread for thread in threading.enumerate() if thread.name.startswith(SERVICE_WORKERS)}


def work_going_on(before: set[threading.Thread], seconds: float) -> list[str]:
    # Waits, for the time given at most, until the service's work begun since the threads given
    # has ended, and names what still goes on then.
    deadline = time.monotonic() + seconds
    while (working := service_work() - before) and time.monotonic() < deadline:
        for thread in working:
            thread.join(max(0.0, deadline - time.monotonic()))
    return sorted(thread.name for thread in service_work() - before)


def found_program(program: Path) -> Path | None:
    found = shutil.which(program)
    return None if found is None else Path(found)


def pytest_runtest_setup(item: pytest.Item) -> None:
    for marker, programs in MARKED_PROGRAMS.items():
        missing = [str(program) for program in programs if found_program(program) is None]
        if item.get_closest_marker(marker) and missing:
            pytest.skip(f"{', '.join(missing)} not found: {SETTING_HINT[marker]}")


@pytest.fixture(autouse=True)
def no_page_host(monkeypatch: pytest.MonkeyPatch) -> None:
    # The app's own host serves the kept pages, even where the shell that runs the tests names a
    # page host of its own, which the service read once, as it was imported. A build of the app
    # is told the page host it is built for (built_app.py), and a test that needs one names it.
    monkeypatch.setattr(api.settings, "page_origin", None)


@pytest.fixture
def chrome() -> Path:
    found = found_program(APP_SETTINGS.browser)
    if found is None:
        pytest.fail("a test that needs Chrome is marked chrome")
    return found


@pytest.fixture
def webkit() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        engine = playwright.webkit
        if not Path(engine.executable_path).exists():
            pytest.skip("Playwright's WebKit not found: run uv run playwright install webkit")
        browser = engine.launch()
        yield browser
        browser.close()


@pytest.fixture
def pdf_engine() -> Path:
    found = found_program(APP_SETTINGS.pdf_engine)
    if found is None:
        pytest.fail("a test that needs MinerU is marked mineru")
    return found


@pytest.fixture
def standin_pdf_engine(tmp_path: Path) -> Callable[..., Path]:
    # The command of a stand-in for MinerU that replays the engine's stored results for a
    # sample of the PDF fixtures, or the results given in their place.
    def engine_for(sample: str, results: Path | None = None) -> Path:
        named = (
            sample
            if results is None
            else f"{sample}{pdf_engine_standin.RESULTS_SEPARATOR}{results}"
        )
        engine = tmp_path / f"mineru-{sample}{'' if results is None else '-changed'}"
        engine.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{pdf_engine_standin.__file__}" "{named}" "$@"\n'
        )
        engine.chmod(0o755)
        return engine

    return engine_for


@pytest.fixture(scope="session")
def served_model() -> Iterator[ModelStandin]:
    with model_standin() as standin:
        yield standin


@pytest.fixture
def model(served_model: ModelStandin, monkeypatch: pytest.MonkeyPatch) -> ModelStandin:
    # The stand-in model, answering digests until a test tells it otherwise, and the openai
    # package's clients sent to it.
    served_model.reset(digest_reply)
    for name, value in MODEL_ADDRESS.items():
        monkeypatch.setenv(name, value)
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return served_model


@pytest.fixture(scope="session")
def served_embedder() -> Iterator[EmbeddingStandin]:
    with embedding_standin() as standin:
        yield standin


@pytest.fixture
def embedder(
    served_embedder: EmbeddingStandin, monkeypatch: pytest.MonkeyPatch
) -> Iterator[EmbeddingStandin]:
    # The stand-in embedding engine, away until a test brings it up, reached without a proxy.
    served_embedder.reset()
    for name in PROXY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    yield served_embedder
    served_embedder.reset()


@pytest.fixture
def start_app(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    standin_pdf_engine: Callable[[str], Path],
    model: ModelStandin,
    embedder: EmbeddingStandin,
) -> Iterator[Callable[..., App]]:
    # Starts the service on the test's library, its models speaking the wire API given, its
    # embedding engine the stand-in by the name of the model given, translating into the
    # language given, with the poller that the maker given makes on its library and intake, and
    # on the library in the test's folder of the name given.
    site = Site()
    # A source and the pictures of its page are asked of the stand-in site, whatever host
    # they name.
    monkeypatch.setattr(egress, "public_transport", lambda: httpx.MockTransport(site.answer))
    monkeypatch.setattr(intake, "FETCH_LIMIT_SECONDS", LOWERED_FETCH_SECONDS)
    monkeypatch.setattr(intake, "FETCH_LIMIT_BYTES", LOWERED_FETCH_BYTES)
    engines = intake.Engines(
        pdf=standin_pdf_engine("trap"),
        recogniser=speech.Recogniser(
            base_url="https://speech.test/v1", api_key=SecretStr("unused"), model="none"
        ),
        browser=Path("no-such-browser"),
        speakers=Path("no-such-speaker-engine"),
    )
    started: list[App] = []
    # Every connection made to a database while the test runs, and the service's work that goes
    # on from before it, which is not this test's.
    made: list[DBAPIConnection] = []

    def note(connection: DBAPIConnection, record: ConnectionPoolEntry) -> None:
        made.append(connection)

    sqlalchemy.event.listen(Pool, "connect", note)
    before = service_work()
    # The service's own providers of its namer, its translator, its poller, the trash's sweeper
    # and its models, called anew for each start.
    made_namer = api.namer.__wrapped__
    made_translator = api.translator.__wrapped__
    made_poller = api.poller.__wrapped__
    made_sweeper = api.trash_sweeper.__wrapped__
    made_language_model = api.language_model.__wrapped__
    made_answering_model = api.answering_model.__wrapped__
    made_pdf_works_model = api.pdf_works_model.__wrapped__
    made_flash_model = api.flash_model.__wrapped__
    made_flash_queue = api.flash_queue.__wrapped__
    made_glm_pace = api.glm_pace.__wrapped__

    def start(
        wire_api: WireApi = WireApi.RESPONSES,
        embedding_model: str = EMBEDDING_MODEL,
        language: str = api.settings.language,
        poller: Callable[[], Poller] = made_poller,
        folder: str = DATA_FOLDER,
        sweeper: Callable[[], TrashSweeper] = made_sweeper,
        glm_key: str | None = None,
    ) -> App:
        store = LibraryStore(tmp_path / folder)
        monkeypatch.setattr(api, "library_store", lambda: store)
        index = search.BlockIndex(
            store=store,
            engine=embedding.EmbeddingEngine(
                base_url=EMBEDDING_BASE_URL,
                api_key=SecretStr(EMBEDDING_KEY),
                model=embedding_model,
            ),
        )
        monkeypatch.setattr(api, "block_index", lambda: index)
        finding = Finder(store=store)
        monkeypatch.setattr(api, "finder", lambda: finding)

        # The namer, the translator and the models are made anew for each start by the service's
        # own providers, on the test's library, speaking the wire API given. The default model
        # of translations has a name of its own, so that the stand-in tells its requests from
        # those of the model that writes digests. GLM's endpoint is the stand-in's, reached
        # with no key until a test gives one, and its pace, made anew too, is too quick to
        # hold a test back until a test sets it. The intake, whose engines are stand-ins, is
        # made here, with the service's namer.
        monkeypatch.setattr(api.settings, "wire_api", wire_api)
        monkeypatch.setattr(api.settings, "model", STANDIN_MODEL)
        monkeypatch.setattr(api.settings, "translation_model", TRANSLATION_MODEL)
        monkeypatch.setattr(api.settings, "glm_base_url", GLM_BASE_URL)
        monkeypatch.setattr(api.settings, "glm_api_key", SecretStr(glm_key) if glm_key else None)
        monkeypatch.setattr(api.settings, "glm_requests_per_minute", UNHURRIED_GLM_REQUESTS)
        monkeypatch.setattr(api, "glm_pace", cache(made_glm_pace))
        monkeypatch.setattr(api, "language_model", cache(made_language_model))
        monkeypatch.setattr(api, "answering_model", cache(made_answering_model))
        monkeypatch.setattr(api, "flash_model", cache(made_flash_model))
        monkeypatch.setattr(api, "pdf_works_model", cache(made_pdf_works_model))
        monkeypatch.setattr(api.settings, "language", language)
        # The namer and the queue of flashes take the providers of models as they stand now: a
        # test that gives either another model sets its own, for setting the service's provider
        # later does not reach it.
        naming = made_namer()
        monkeypatch.setattr(api, "namer", lambda: naming)
        flashing = made_flash_queue()
        monkeypatch.setattr(api, "flash_queue", lambda: flashing)
        reader = intake.Intake(
            store=store,
            readers=api.READERS,
            engines=engines,
            namer=naming,
            flashes=flashing,
            recognition=Recognition(store, api.pdf_works_model, api.preference_defaults),
        )
        monkeypatch.setattr(api, "intake", lambda: reader)
        translating = made_translator()
        monkeypatch.setattr(api, "translator", lambda: translating)
        polling = poller()
        monkeypatch.setattr(api, "poller", lambda: polling)
        # The trash's deletions by themselves, on the test's library, with the clock and the
        # interval the maker given gives them.
        sweeping = sweeper()
        monkeypatch.setattr(api, "trash_sweeper", lambda: sweeping)
        client = TestClient(api.app)
        client.__enter__()
        started.append(App(client, store, site, model, index))
        return started[-1]

    yield start
    # A request the stand-in holds is let go, so that the index's work ends with the service,
    # and so is a fetch the stand-in site holds, so that its reading ends.
    embedder.reset()
    site.let_go()
    # The service stops its workers without waiting for the work they have under way. A poll, a
    # reading or the index's work that goes on after the library has closed puts the connection
    # it used back into the pool the closing let go of, or opens one anew, and nothing closes
    # either: the collector finds it open in a later test, and warns. So that work is waited for,
    # and every connection the test made is closed. A service that a judgment left standing
    # never stops, and its test has failed: nothing of it is waited for.
    try:
        for app in started:
            if app.running:
                app.exit()
        standing = any(not app.stopped for app in started)
        going_on = [] if standing else work_going_on(before, WORK_END_SECONDS)
    finally:
        sqlalchemy.event.remove(Pool, "connect", note)
    if going_on:
        pytest.fail(
            f"the service's work went on {WORK_END_SECONDS:g} seconds after it stopped and the"
            f" test let go of all it held, so its connections to the library stay open:"
            f" {', '.join(going_on)}"
        )
    if not standing:
        for connection in made:
            connection.close()


@pytest.fixture
def app(start_app: Callable[..., App]) -> App:
    return start_app()


@pytest.fixture
def feed_sites(monkeypatch: pytest.MonkeyPatch) -> FeedSites:
    # The stand-in sites that a feed is polled and found from, and yt-dlp beside them, with the
    # limits of a fetch and of a discovery lowered, by the names the modules give them. A host
    # that a route of RSSHub names is looked up as public_site looks one up, with no name but
    # localhost known.
    standin = FeedSites()
    monkeypatch.setattr(egress, "public_transport", standin.transport)
    monkeypatch.setattr(socket, "getaddrinfo", resolver(LOCAL_NAMES))
    monkeypatch.setattr(httpx, "Client", standin.client())
    monkeypatch.setattr(media, "HeldDownloader", standin.yt_dlp.youtube_dl())
    for module in (fetcher, discovery):
        monkeypatch.setattr(module, "FEED_LIMIT_SECONDS", LOWERED_FEED_SECONDS)
        monkeypatch.setattr(module, "FEED_LIMIT_BYTES", LOWERED_FEED_BYTES)
    monkeypatch.setattr(discovery, "PAGE_LIMIT_SECONDS", LOWERED_PAGE_SECONDS)
    monkeypatch.setattr(discovery, "PAGE_LIMIT_BYTES", LOWERED_PAGE_BYTES)
    monkeypatch.setattr(discovery, "DISCOVERY_LIMIT_SECONDS", LOWERED_DISCOVERY_SECONDS)
    return standin


@pytest.fixture
def feeds(start_app: Callable[..., App], request: pytest.FixtureRequest) -> Iterator[FeedStandin]:
    # The feeds that a service started with feeds.poller as its poller's maker finds and polls,
    # the clock it reads, and the interval between its polls, which a test may give as the
    # fixture's parameter. A call the test still holds is cut off before the services stop.
    standin = FeedStandin(interval=getattr(request, "param", INTERVAL))
    yield standin
    standin.let_go()


@pytest.fixture
def subscribing_app(start_app: Callable[..., App], feeds: FeedStandin) -> App:
    return start_app(poller=feeds.poller)


@pytest.fixture
def held_reading(subscribing_app: App, feeds: FeedStandin) -> str:
    # The address of a posting whose reading is held until the test ends, so that no other
    # posting is admitted meanwhile.
    return reading_held(subscribing_app, feeds)


@pytest.fixture
def public_site(monkeypatch: pytest.MonkeyPatch) -> Iterator[PublicSite]:
    # The site served, its names led to it by a stand-in for the judgment, and every other
    # host judged as egress judges it, after the stand-in resolver's lookup.
    served = PublicSite()
    judged = egress.public_connection
    with unix_server(served, lifespan="off") as path:

        def connection(host: str, port: int, limit: float) -> socket.socket:
            if host not in served.public_names | served.servers.keys():
                return judged(host, port, limit)
            secure = served.secure if port == HTTPS_PORT else None
            local = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            local.connect(str(served.servers.get(host, secure or path)))
            return local

        monkeypatch.setattr(egress, "public_connection", connection)
        monkeypatch.setattr(socket, "getaddrinfo", resolver(served.names))
        yield served


@pytest.fixture
def pdf_flash(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api.settings, "glm_api_key", SecretStr(GLM_KEY))
