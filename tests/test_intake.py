import subprocess
import sys
from collections.abc import Callable
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx2
import openai
import pytest
from hypothesis import given
from hypothesis import strategies as st
from playwright.sync_api import Error as PlaywrightError
from pydantic import SecretStr

from infonium import browser, guard, intake, speech, webpage
from infonium.document import (
    BROKEN_OFF_SOURCE,
    HTML_MEDIA_TYPE,
    LITTLE_TEXT_WORDS,
    NO_TEXT,
    WORD_GAP,
    UnreadableSource,
    turned_away,
    word_count,
)
from infonium.library import LOCAL_OWNER
from infonium.reasons import (
    CUT_SHORT,
    MODEL_ENDPOINT,
    MODEL_FAILED,
    REASON_LIMIT_CHARACTERS,
    failure_reason,
    kept_reason,
    said_of,
    shown_reason,
    told_reason,
    with_endpoint_unnamed,
)
from tests.public_sites import PublicSite, moved
from tests.service import new_owner
from tests.test_guard import check_addresses

URL = "https://example.test/posts/night-train"
PLAIN_FILE = "source"
ENGINES = intake.Engines(
    pdf=Path("mineru"),
    recogniser=speech.Recogniser(
        base_url="http://127.0.0.1:1/v1", api_key=SecretStr("unused"), model="none"
    ),
    browser=Path("google-chrome"),
    speakers=Path("no-such-speaker-engine"),
)
VOCABULARY = ("river", "sleeper", "ledger", "harbour", "window", "morning", "letter", "valley")
# What a stand-in browser may fail with besides UnreadableSource: what Python, Playwright and
# a program that ends badly raise.
OTHER_FAILURE_KINDS = (ValueError, OSError, RuntimeError, KeyError, TimeoutError, PlaywrightError)

RenderedPageFunction = Callable[[str, Path, Path], browser.RenderedPage]


def page(words: int, title: str = "A post about trains") -> bytes:
    text = " ".join(VOCABULARY[number % len(VOCABULARY)] for number in range(words))
    body = f"<article><p>{text}</p></article>" if words else "<div id='root'></div>"
    return (
        f"<!doctype html><html><head><title>{title}</title></head><body>{body}</body></html>"
    ).encode()


def page_text(content: bytes) -> webpage.PageText:
    return webpage.page_text(content, URL)


little_pages = st.integers(0, LITTLE_TEXT_WORDS - 1).map(page)
# Where the browser may land with a page that is no check: where it was sent, or further on.
landing_addresses = st.one_of(
    st.just(URL),
    st.builds(lambda path: f"https://example.test/{path}", st.sampled_from(VOCABULARY)),
)
any_pages = st.integers(0, LITTLE_TEXT_WORDS + 50).map(page)
other_failures = st.one_of(
    st.builds(lambda kind, said: kind(said), st.sampled_from(OTHER_FAILURE_KINDS), st.text()),
    st.builds(
        subprocess.CalledProcessError, st.integers(-15, 255), st.just(list(browser.RENDERER))
    ),
)


def completed(
    content: bytes, landed: str, broken: bool, broken_off: list[bool]
) -> RenderedPageFunction:
    # A browser that renders the page as `content`, at the address it lands at.
    def rendered_page(url: str, directory: Path, program: Path) -> browser.RenderedPage:
        file = directory / browser.RENDERED_FILE
        file.write_bytes(content)
        return browser.RenderedPage(
            file=file, address=landed, broken_off_by_network=broken, broken_off=broken_off
        )

    return rendered_page


def failing(failure: Exception) -> RenderedPageFunction:
    def rendered_page(url: str, directory: Path, program: Path) -> browser.RenderedPage:
        raise failure

    return rendered_page


def never_called(url: str, directory: Path, program: Path) -> browser.RenderedPage:
    raise AssertionError(f"a page whose HTML holds enough words was rendered: {url}")


def read_page(plain: bytes, rendered_page: RenderedPageFunction) -> intake.Readout:
    # The page read from URL, whose server answered with `plain`, in a browser stood in for.
    with TemporaryDirectory() as folder, patch.object(browser, "rendered_page", rendered_page):
        file = Path(folder) / PLAIN_FILE
        file.write_bytes(plain)
        source = intake.Source(file=file, media_type=HTML_MEDIA_TYPE, reference=URL)
        return intake.page_readout(URL, source, Path(folder), ENGINES)


@given(plain=little_pages, failure=other_failures)
def test_a_failure_other_than_an_unreadable_source_passes_through_unchanged(
    plain: bytes, failure: Exception
) -> None:
    with pytest.raises(type(failure)) as raised:
        read_page(plain, failing(failure))
    assert raised.value is failure, (
        f"reading a page replaced the browser's {type(failure).__name__} with {raised.value!r}"
    )


@given(plain=little_pages, reason=st.text())
def test_a_failed_rendering_keeps_the_plain_reading_exactly_when_it_has_text(
    plain: bytes, reason: str
) -> None:
    failure = UnreadableSource(reason)
    plain_text = page_text(plain)
    if plain_text.blocks:
        readout = read_page(plain, failing(failure))
        assert readout.file.name == PLAIN_FILE, "a failed rendering did not keep the plain page"
        assert readout.extracted.blocks == plain_text.blocks, (
            "a failed rendering kept another text than the plain reading's"
        )
    else:
        with pytest.raises(UnreadableSource) as raised:
            read_page(plain, failing(failure))
        assert raised.value is failure, (
            "a page without text whose rendering failed did not fail with the browser's reason"
        )


@st.composite
def checks_answered_to_the_browser(draw: st.DrawFn) -> tuple[bytes, str]:
    # A short check that a site answers the browser with, as the browser renders it, and the
    # address the browser lands at: known by its title, or by that address alone.
    words = draw(st.integers(1, LITTLE_TEXT_WORDS - 1))
    if draw(st.booleans()):
        return page(words, title=draw(st.sampled_from(sorted(guard.CHECK_TITLES)))), URL
    return page(words), draw(check_addresses())


@given(plain=little_pages, check=checks_answered_to_the_browser())
def test_a_check_answered_to_the_browser_is_a_failed_rendering(
    plain: bytes, check: tuple[bytes, str]
) -> None:
    content, landed = check
    rendering = completed(content, landed, broken=False, broken_off=[False])
    plain_text = page_text(plain)
    if plain_text.blocks:
        readout = read_page(plain, rendering)
        assert (readout.file.name, readout.extracted.blocks) == (PLAIN_FILE, plain_text.blocks), (
            f"a check the browser met at {landed} replaced the plain reading"
        )
    else:
        with pytest.raises(UnreadableSource) as raised:
            read_page(plain, rendering)
        assert str(raised.value) == turned_away(URL), (
            f"a page without text whose rendering met a check at {landed} did not fail as "
            "turned away"
        )


@given(
    plain=little_pages,
    rendered=any_pages,
    landed=landing_addresses,
    broken=st.booleans(),
    broken_off=st.lists(st.booleans(), min_size=1, max_size=browser.RENDERING_ATTEMPTS),
)
def test_a_completed_rendering_keeps_the_reading_with_more_words(
    plain: bytes, rendered: bytes, landed: str, broken: bool, broken_off: list[bool]
) -> None:
    plain_text, rendered_text = page_text(plain), webpage.page_text(rendered, landed)
    if plain_text.blocks or rendered_text.blocks:
        readout = read_page(plain, completed(rendered, landed, broken, broken_off))
        rendered_kept = word_count(rendered_text.blocks) > word_count(plain_text.blocks)
        fuller, file = (
            (rendered_text, browser.RENDERED_FILE) if rendered_kept else (plain_text, PLAIN_FILE)
        )
        assert (readout.file.name, readout.extracted.blocks) == (file, fuller.blocks), (
            "a completed rendering did not keep the reading with more words"
        )
    else:
        # With no text on either side, the reason is the network's when it broke the page off.
        reason = BROKEN_OFF_SOURCE if broken else NO_TEXT
        with pytest.raises(UnreadableSource) as raised:
            read_page(plain, completed(rendered, landed, broken, broken_off))
        assert str(raised.value) == reason.format(source=URL), (
            f"a page without text, broken off by the network: {broken}, failed with the "
            f"wrong reason {raised.value}"
        )


@given(plain=st.integers(LITTLE_TEXT_WORDS, 2 * LITTLE_TEXT_WORDS).map(page))
def test_a_page_whose_html_holds_enough_words_is_read_without_the_browser(plain: bytes) -> None:
    readout = read_page(plain, never_called)
    assert readout.extracted.blocks == page_text(plain).blocks, (
        "a page whose HTML holds enough words was not read from its HTML"
    )


ERROR_KINDS = (ValueError, OSError, RuntimeError, KeyError, UnreadableSource)
REASON_LENGTH = REASON_LIMIT_CHARACTERS + len(CUT_SHORT)
one_line_texts = (
    st.text(st.characters(exclude_categories=["Cs", "Cc", "Z"]), min_size=1)
    .map(str.strip)
    .filter(bool)
)
# Such texts written again and again, to more characters than a reason keeps.
long_lines = one_line_texts.map(lambda text: text * (REASON_LIMIT_CHARACTERS // len(text) + 1))


def is_one_line(reason: str) -> bool:
    return reason == WORD_GAP.join(reason.split())


@given(kind=st.sampled_from(ERROR_KINDS), said=st.text())
def test_a_reason_is_one_line_a_person_reads(kind: type[Exception], said: str) -> None:
    reason = failure_reason(kind(said))
    assert is_one_line(reason), f"a reason was not given on one line: {reason!r}"
    assert len(reason) <= REASON_LENGTH, f"a reason of {len(reason)} characters was kept whole"


@given(kind=st.sampled_from(ERROR_KINDS), said=st.text())
def test_a_reason_says_something(kind: type[Exception], said: str) -> None:
    assert failure_reason(kind(said)), f"an error saying {said!r} was given no reason"


@given(kind=st.sampled_from(ERROR_KINDS), said=st.text(st.sampled_from(" \t\n\x85"), min_size=1))
def test_an_error_that_says_only_spaces_is_given_a_reason(kind: type[Exception], said: str) -> None:
    assert failure_reason(kind(said)), f"an error saying {said!r} was given no reason"


@given(
    lines=st.lists(one_line_texts | long_lines, min_size=1, max_size=4),
    status=st.integers(1, 255),
)
def test_a_program_that_fails_is_given_by_the_last_line_it_wrote(
    lines: list[str], status: int
) -> None:
    written = "".join(f"[aac @ 0x5581d0a0] {line}\n \n" for line in lines)
    error = subprocess.CalledProcessError(status, ["ffmpeg", "-i", "source"], stderr=written)
    line = WORD_GAP.join(lines[-1].split())
    longer = len(line) > REASON_LIMIT_CHARACTERS
    expected = f"{line[:REASON_LIMIT_CHARACTERS]}{CUT_SHORT}" if longer else line
    reason = failure_reason(error)
    assert reason == expected, (
        f"a program that failed was not given by the last line it wrote: {reason!r}"
    )


@given(status=st.integers(1, 255), module=st.sampled_from(["infonium.browser", "speech"]))
def test_a_program_that_fails_without_a_word_is_named_with_how_it_ended(
    status: int, module: str
) -> None:
    silent = subprocess.CalledProcessError(status, [sys.executable, "-m", module, "work"], "")
    overdue = subprocess.TimeoutExpired(["/usr/local/bin/mineru", "-p", "file.pdf"], 90.5)
    assert failure_reason(silent) == f"{module} ended with status {status}", (
        "a program that ended without a word was not named with its status"
    )
    assert failure_reason(overdue) == "mineru took longer than 90.5 seconds", (
        "a program that ran out of time was not named with its time"
    )


def unanswered(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError("connection refused", request=request)


# A key a service is reached with, which neither a page of the service nor its address holds.
secrets = st.from_regex(r"[A-Za-z]{5,12}[0-9]{2}", fullmatch=True)


@given(secret=secrets, status=st.integers(400, 599))
def test_a_service_that_failed_is_given_without_the_secrets_of_its_address(
    secret: str, status: int
) -> None:
    page = "<html><body>" + "<p>The upstream did not answer in time.</p>\n" * 400 + "</body></html>"
    answered = httpx2.MockTransport(lambda request: httpx2.Response(status, html=page))
    for transport in (answered, httpx2.MockTransport(unanswered)):
        client = openai.OpenAI(
            base_url=f"https://reader:{secret}@speech.test/v1",
            default_query={"key": secret},
            api_key="unused",
            max_retries=0,
            http_client=httpx2.Client(transport=transport),
        )
        with pytest.raises(openai.APIError) as raised:
            client.audio.transcriptions.create(file=("a.wav", b"RIFF", "audio/wav"), model="m")
        reason = failure_reason(raised.value)
        assert secret not in reason, f"a reason holds a secret of the address it names: {reason}"
        assert reason.startswith("https://speech.test/v1/audio/transcriptions "), (
            f"a reason does not name the address that was asked: {reason}"
        )
        assert is_one_line(reason) and len(reason) <= REASON_LENGTH, "a reason is not one line"


# Endpoints of models, as a relay's may be: a name of the internet with a port, and names of a
# local network, one with a port and a word of what the admin is told in its place, one without a
# port and inside other words; each with what the admin is told for it where the endpoint names
# itself, in capitals: a name of one word without its port stays, as the same word may be one of
# what was said. Then an engine behind the same API, whose address the admin is told; and what
# each is asked for.
RELAYS = {"relay.example.test:8443": MODEL_ENDPOINT, "model:8000": MODEL_ENDPOINT, "api": "API"}
ENGINE = "engine.test"
ASKED_OF_A_MODEL: dict[str, Callable[[openai.OpenAI], object]] = {
    "responses": lambda client: client.responses.create(model="m", input="?"),
    "chat completions": lambda client: client.chat.completions.create(
        model="m", messages=[{"role": "user", "content": "?"}]
    ),
}
ASKED_OF_AN_ENGINE: dict[str, Callable[[openai.OpenAI], object]] = {
    "transcriptions": lambda client: client.audio.transcriptions.create(
        file=("a.wav", b"RIFF", "audio/wav"), model="m"
    ),
    "embeddings": lambda client: client.embeddings.create(model="m", input=["?"]),
}


def echoed(endpoint: str) -> str:
    # What an endpoint answers when it fails: it names itself again, in capitals too, beside
    # words that hold its host's name.
    return (
        f"the upstream of https://{endpoint}/v1 is busy, as {endpoint.upper()} says; "
        "rapid retries of models failed"
    )


def failures_at(
    endpoint: str, status: int, asking: Callable[[openai.OpenAI], object]
) -> list[openai.APIError]:
    # The failures of a request to an endpoint: one it answers with a status, naming itself,
    # and one it does not answer.
    answered = httpx2.MockTransport(lambda request: httpx2.Response(status, text=echoed(endpoint)))
    failures = []
    for transport in (answered, httpx2.MockTransport(unanswered)):
        client = openai.OpenAI(
            base_url=f"https://{endpoint}/v1",
            api_key="unused",
            max_retries=0,
            http_client=httpx2.Client(transport=transport),
        )
        with pytest.raises(openai.APIError) as raised:
            asking(client)
        failures.append(raised.value)
    return failures


@given(status=st.integers(400, 599))
def test_a_models_failure_is_told_to_every_reader_without_its_endpoints_address(
    status: int,
) -> None:
    for (relay, named), (asked, asking) in product(RELAYS.items(), ASKED_OF_A_MODEL.items()):
        told_admin = [
            f"{MODEL_ENDPOINT} answered {status}: the upstream of {MODEL_ENDPOINT}/v1 is busy, "
            f"as {named} says; rapid retries of models failed",
            f"{MODEL_ENDPOINT} did not answer: Connection error.",
        ]
        failures = failures_at(relay, status, asking)
        for failure, expected in zip(failures, told_admin, strict=True):
            logged = failure_reason(failure)
            assert relay in logged, f"the log was not given the endpoint's address: {logged}"
            admin = told_reason(failure, LOCAL_OWNER)
            assert admin == expected, (
                f"the admin was told a failure of {relay}, asked for {asked}, as {admin!r}"
            )
            assert told_reason(failure, new_owner()) == MODEL_FAILED, (
                f"another account was told more of a failure of {relay}, asked for {asked}"
            )
            assert (
                shown_reason(logged) == shown_reason(admin) == kept_reason(failure, LOCAL_OWNER)
            ), (
                f"a reason of {relay}, asked for {asked}, kept as the log has it is shown as "
                f"{shown_reason(logged)!r}"
            )
    for asked, asking in ASKED_OF_AN_ENGINE.items():
        for failure in failures_at(ENGINE, status, asking):
            admin = told_reason(failure, LOCAL_OWNER)
            assert admin == said_of(failure) and ENGINE in admin, (
                f"the admin was not told the engine asked for {asked} by its address: {admin}"
            )
            assert shown_reason(failure_reason(failure)) == failure_reason(failure), (
                f"a kept reason of the engine asked for {asked} was shown without its address"
            )
            assert ENGINE not in told_reason(failure, new_owner()), (
                f"another account was told the address of an engine asked for {asked}"
            )


# Addresses of models' endpoints, each with what may be said beside it and what the admin is
# told of that: a name of the endpoint stands on its own, in any case and after an escape of
# JSON's or an address's, and may end a longer name; a host of one word goes only where it
# stands in an address; a host given with a last dot goes without it too; and a name that only
# begins with the endpoint's, or holds it inside, is another, and stays.
ENDPOINT_NAMES = (
    (
        "https://relay.example.test:8443/v1/responses",
        "RELAY.example.test:8443 and status.relay.example.test, not relay.example.testing or "
        "relay.example.test.cdn.test",
        f"{MODEL_ENDPOINT} and status.{MODEL_ENDPOINT}, not relay.example.testing or "
        "relay.example.test.cdn.test",
    ),
    (
        "http://model:8000/v1/chat/completions",
        "The model m does not exist at https://model:8000/v1 or model:9000; model: m",
        f"The model m does not exist at {MODEL_ENDPOINT}/v1 or {MODEL_ENDPOINT}:9000; model: m",
    ),
    (
        "http://relay:3000/v1/responses",
        r"http://relay/v1, //relay/v1, https:\/\/relay\/v1, key@relay and relay:443 are down; "
        "relay says no",
        rf"http://{MODEL_ENDPOINT}/v1, //{MODEL_ENDPOINT}/v1, https:\/\/{MODEL_ENDPOINT}\/v1, "
        rf"key@{MODEL_ENDPOINT} and {MODEL_ENDPOINT}:443 are down; relay says no",
    ),
    (
        "https://relay.example.test./v1/responses",
        "relay.example.test says no at https://relay.example.test/v1",
        f"{MODEL_ENDPOINT} says no at {MODEL_ENDPOINT}/v1",
    ),
    (
        "https://relay.example.test:8443/v1/responses",
        r'{"error": "failed\nrelay.example.test said 502 to \u0027RELAY.example.test:8443\u0027", '
        r'"at": "https%3A%2F%2Frelay.example.test%2Fv1"}',
        rf'{{"error": "failed\n{MODEL_ENDPOINT} said 502 to \u0027{MODEL_ENDPOINT}\u0027", '
        rf'"at": "https%3A%2F%2F{MODEL_ENDPOINT}%2Fv1"}}',
    ),
    (
        "http://api/v1/responses",
        "an invalid api key, as API says at https://api/v1, upstream of https://api.openai.test",
        f"an invalid api key, as API says at {MODEL_ENDPOINT}/v1, upstream of "
        "https://api.openai.test",
    ),
    (
        "http://10.0.0.7:8000/v1/responses",
        "10.0.0.7 is down, not 10.0.0.70 or 110.0.0.7",
        f"{MODEL_ENDPOINT} is down, not 10.0.0.70 or 110.0.0.7",
    ),
    (
        "http://[::1]:8000/v1/responses",
        "[::1]:8000 and http://[::1]:8000/v1 refused, not fe80::1",
        f"{MODEL_ENDPOINT} and {MODEL_ENDPOINT}/v1 refused, not fe80::1",
    ),
)


@pytest.mark.parametrize(("endpoint", "said", "told"), ENDPOINT_NAMES)
def test_the_admin_is_told_a_models_endpoint_unnamed_where_its_name_stands_alone(
    endpoint: str, said: str, told: str
) -> None:
    assert with_endpoint_unnamed(said, httpx2.URL(endpoint)) == told


# Addresses a reader may give that lead off the public internet: one on loopback, by address
# and by name, one of a home network, and public ones that redirect to an address of a private
# network and to one of this machine.
OFF_THE_INTERNET = (
    "http://127.0.0.1:8750/v1/models",
    "http://localhost:8750/v1/models",
    "http://192.168.0.1/",
    "http://news.test/moved",
    "http://news.test/home",
)
REDIRECTED_TO = {"/moved": "http://10.1.2.3/admin", "/home": "http://127.0.0.1:8750/v1/models"}


@pytest.mark.parametrize("address", OFF_THE_INTERNET)
def test_a_link_that_leads_off_the_public_internet_is_refused_by_its_own_address(
    public_site: PublicSite, tmp_path: Path, address: str
) -> None:
    public_site.answers.update({path: moved(target) for path, target in REDIRECTED_TO.items()})
    with pytest.raises(UnreadableSource) as refused:
        intake.fetched(address, tmp_path)
    assert (
        str(refused.value) == f"{address} leads to an address that is not on the public internet"
    ), (
        f"a link that leads off the public internet was not refused by its own address alone: "
        f"{refused.value}"
    )


# E11: a name that has no address and a name of an address of a home network are told to the
# admin as they are, and to another reader alike, as the address the reader gave not reached:
# told apart, they would tell which names this machine's networks hold.
NAMELESS = "http://nowhere.test/"
HOME_NAME = "router.test"
NAMED_HOME = f"http://{HOME_NAME}/"
GIVEN = "<address>"


def test_a_name_that_has_no_address_and_one_of_a_home_network_read_alike_for_an_account(
    public_site: PublicSite, tmp_path: Path
) -> None:
    public_site.names[HOME_NAME] = ("192.168.0.1",)
    account = new_owner()
    told: dict[str, tuple[str, str]] = {}
    for address in (NAMELESS, NAMED_HOME):
        with pytest.raises(UnreadableSource) as refused:
            intake.fetched(address, tmp_path)
            pytest.fail(f"{address} was fetched")
        told[address] = (
            told_reason(refused.value, LOCAL_OWNER).replace(address, GIVEN),
            told_reason(refused.value, account).replace(address, GIVEN),
        )
    admin = {address: reasons[0] for address, reasons in told.items()}
    shared = {address: reasons[1] for address, reasons in told.items()}
    assert len(set(admin.values())) == len(admin), f"the admin was told them alike: {admin}"
    assert set(shared.values()) == {f"{GIVEN} could not be reached"}, (
        f"another reader was told them apart, or more than that each was not reached: {shared}"
    )
