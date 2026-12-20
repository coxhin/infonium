import math
import os
import re
import sys
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event, Thread
from typing import Annotated, Literal
from urllib.parse import quote, quote_plus

import httpx
from pydantic import Field, SecretStr, TypeAdapter, ValidationError

from infonium import egress, lineage
from infonium.document import (
    NOT_PUBLIC_SOURCE,
    OVERDUE_SOURCE,
    UNREACHABLE,
    Tagged,
    error_text,
)
from infonium.subscriptions import pageview
from infonium.subscriptions.discovery import (
    Discovered,
    RoutesAsked,
    discovered_feed,
    is_route,
    polled_route,
    rsshub_instance,
    rsshub_query,
    with_advice,
    without_instance,
)
from infonium.subscriptions.feed import UnreadableFeed
from infonium.subscriptions.fetcher import (
    Changed,
    Fetched,
    Validators,
    fetched_feed,
    shown,
    unreached,
)
from infonium.subscriptions.page_feed import PagePreview, PageRule, extract_page, static_page
from infonium.subscriptions.page_links import page_link

# The fetcher of feeds that infonium has built in: a program of the kind a plugin's fetcher is,
# run once for each operation, its command and its answer in JSON. It polls a feed, or finds
# the feed an address leads to, and reads it, fetching and reading alike in a process of its
# own, as a media page is fetched in one: no check from inside a process holds every bound
# against another site's bytes, which may inflate, trickle, or make a parser or a pattern
# grow. The service parses, matches and inflates none of them.
FETCHER = [sys.executable, lineage.RUN_AS_MODULE, __spec__.name]
# It takes, of infonium's environment, the PATH, the locale, the proxies, which httpx reads for
# the RSSHub instance alone, and yt-dlp's own settings, as the fetcher of media pages does: every
# other address is fetched through egress, which takes no proxy.
FETCHER_TAKES = re.compile(
    "|".join((lineage.SEARCH_PATH, lineage.LOCALE, lineage.PROXIES, lineage.YTDLP_SETTINGS))
)
# The most data it may hold, its start among it: 20 MiB of unclosed elements took feedparser
# 37 s and 3.2 GiB. The bound is on data, not on address space, of which a program reserves
# many times what it uses. And the longest it may run: a poll's or a discovery's own minute,
# and room to start and to answer.
FETCHER_MEMORY_BYTES = 512 * 1024**2
FETCHER_LIMIT_SECONDS = 75.0
# Memory it holds from its start and gives up first when an operation ends without its result,
# so that it has room left to write its answer.
ANSWER_ROOM_BYTES = 4 * 1024**2
# The folder it is given holds its command and takes its answer. The key of the RSSHub
# instance is given in its environment alone, so that a folder left behind holds no key; and it
# is taken out of whatever the program writes, should a sentence or a traceback carry it.
COMMAND_FILE = "command.json"
ANSWER_FILE = "answer.json"
KEY_VARIABLE = "RSSHUB_ACCESS_KEY"
KEY_SHOWN = "…"
# What the service is told of an operation that ended without its result.
OUTGROWN = "{source} holds more than infonium reads"
# What a reader other than the admin is told of one that met a fault of infonium's own, which
# goes to the service's log.
FETCHER_FAULT = "{source} could not be read, for a fault of infonium's own"
# Endings that polls meet all the time, and a bound that a feed or a host passed, whose place in
# the code says nothing.
EXPECTED_ENDINGS = (
    UnreadableFeed,
    httpx.HTTPError,
    httpx.InvalidURL,
    egress.NotPublicAddress,
    MemoryError,
)
UNANSWERED = "the fetcher of {source} ended without an answer, with status {status}"


class OperationKind(StrEnum):
    POLL = "poll"
    DISCOVERY = "discovery"
    PAGE = "page"


class Poll(Tagged):
    # A feed's address as a subscription keeps it, a web address or a route, where the poll
    # starts from, the RSSHub instance that serves a route, and the routes its reader may ask.
    kind: Literal[OperationKind.POLL] = OperationKind.POLL
    address: str
    validators: Validators
    rsshub: str
    routes: RoutesAsked = RoutesAsked.NAMING_NO_HOST


class Discovery(Tagged):
    # The address a reader gave, the RSSHub instance that serves a route, and the routes the
    # reader may ask.
    kind: Literal[OperationKind.DISCOVERY] = OperationKind.DISCOVERY
    address: str
    rsshub: str
    routes: RoutesAsked = RoutesAsked.NAMING_NO_HOST


class Page(Tagged):
    kind: Literal[OperationKind.PAGE] = OperationKind.PAGE
    address: str
    rule: PageRule | None
    rendered: str | None
    preview: bool


Operation = Annotated[Poll | Discovery | Page, Field(discriminator="kind")]
OPERATION = TypeAdapter(Operation)


class AnswerKind(StrEnum):
    POLLED = "polled"
    FOUND = "found"
    PREVIEWED = "previewed"
    REFUSED = "refused"


class Polled(Tagged):
    kind: Literal[AnswerKind.POLLED] = AnswerKind.POLLED
    fetched: Fetched


class Found(Tagged):
    kind: Literal[AnswerKind.FOUND] = AnswerKind.FOUND
    discovered: Discovered


class Previewed(Tagged):
    kind: Literal[AnswerKind.PREVIEWED] = AnswerKind.PREVIEWED
    page: PagePreview


class Refused(Tagged):
    # Why the operation ended without its result, in the words the admin is told, and in those
    # any other reader is told.
    kind: Literal[AnswerKind.REFUSED] = AnswerKind.REFUSED
    reason: str
    shared: str


FetcherAnswer = Annotated[Polled | Found | Previewed | Refused, Field(discriminator="kind")]
FETCHER_ANSWER = TypeAdapter(FetcherAnswer)
# What the service takes as the answer to each operation.
PAGE_ANSWER = TypeAdapter(Annotated[Previewed | Refused, Field(discriminator="kind")])
PAGE_SLOTS = BoundedSemaphore(6)
BROWSER_SLOTS = BoundedSemaphore(2)
POLL_ANSWER = TypeAdapter(Annotated[Polled | Refused, Field(discriminator="kind")])
DISCOVERY_ANSWER = TypeAdapter(Annotated[Found | Refused, Field(discriminator="kind")])


def nothing_left() -> None:
    # Once its service is gone, the fetcher has nothing of its own to end: lineage ends what it
    # started, as the `file` that Python runs in loading yt-dlp, and the fetcher ends itself.
    return None


def carried_out(operation: Operation, key: str | None) -> FetcherAnswer:
    match operation:
        case Page(address=address, rendered=rendered, rule=rule, preview=preview):
            site, html = static_page(address) if rendered is None else (address, rendered)
            return Previewed(
                page=extract_page(site, html, rule, dynamic=rendered is not None, preview=preview)
            )
        case Poll(address=address, validators=validators, rsshub=rsshub) if is_route(address):
            fetched = polled_route(address, validators, rsshub, key, operation.routes)
            return Polled(fetched=fetched)
        case Poll(address=address, validators=validators, rsshub=rsshub):
            instance = rsshub_instance(rsshub, address, operation.routes)
            return Polled(fetched=fetched_feed(address, validators, instance))
        case Discovery(address=address, rsshub=rsshub):
            return Found(discovered=discovered_feed(address, rsshub, key, operation.routes))


def failed_at(failure: httpx.HTTPError, address: str, key: str | None) -> str:
    # The address whose request failed, where httpx tells it, without the key.
    try:
        return shown(failure.request.url, rsshub_query(key))
    except RuntimeError:
        return address


def without_key(written: str, key: str | None) -> str:
    # What the program writes, with the key taken out however an address wrote it.
    for form in [key, quote(key, safe=""), quote_plus(key)] if key else []:
        written = written.replace(form, KEY_SHOWN)
    return written


def refusal(operation: Operation, said: str) -> str:
    # Every refusal of a discovery ends with what to give instead, as discovered_feed's own do.
    return with_advice(said) if isinstance(operation, Discovery) else said


def told(operation: Operation, ending: Exception, key: str | None) -> str:
    # What ended an operation, in the words a reader is told: what it refused as it stands, a
    # failure of the connection with the address and what failed, a host off the public internet
    # as the address the reader gave leading there, and memory run out as a source that holds
    # more than infonium reads.
    match ending:
        case UnreadableFeed():
            return str(ending)
        case httpx.HTTPError():
            said = unreached(failed_at(ending, operation.address, key), ending)
        case httpx.InvalidURL():
            said = unreached(operation.address, ending)
        case egress.NotPublicAddress():
            said = NOT_PUBLIC_SOURCE.format(source=operation.address)
        case MemoryError():
            said = OUTGROWN.format(source=operation.address)
        case _:
            said = error_text(ending)
    return refusal(operation, said)


def told_shared(operation: Operation, ending: Exception) -> str:
    # What ended an operation, in the words a reader other than the admin is told: what it
    # refused in that reader's form, with the route that an address at the RSSHub instance asks
    # in place of the address; a failure of the connection and a host off the public internet
    # alike, as the address the reader gave not reached; memory run out as it is; and a fault,
    # as no more than that.
    match ending:
        case UnreadableFeed():
            if isinstance(operation, Page):
                return ending.shared
            instance = rsshub_instance(operation.rsshub, operation.address, operation.routes)
            return without_instance(ending.shared, instance, operation.address)
        case httpx.HTTPError() | httpx.InvalidURL() | egress.NotPublicAddress():
            said = UNREACHABLE.format(source=operation.address)
        case MemoryError():
            said = OUTGROWN.format(source=operation.address)
        case _:
            said = FETCHER_FAULT.format(source=operation.address)
    return refusal(operation, said)


def main() -> None:
    # What this module does when it is run as a program: it carries out the operation in the
    # folder it is given and writes its answer beside it. An exception does not cross from one
    # process to another, so whatever ends the operation is answered in the words it would give
    # a reader. Where a fault arose that is neither a refusal, a failure of the connection nor
    # a bound, which polls meet all the time, is written to standard error, the service's own.
    Thread(target=lineage.end_when_abandoned, args=(nothing_left,), daemon=True).start()
    lineage.hold_data_to(FETCHER_MEMORY_BYTES)
    room = bytearray(ANSWER_ROOM_BYTES)
    folder = Path(sys.argv[1])
    operation = OPERATION.validate_json((folder / COMMAND_FILE).read_bytes())
    key = os.environ.get(KEY_VARIABLE) or None
    try:
        answer = carried_out(operation, key)
    except EXPECTED_ENDINGS as ending:
        del room
        answer = Refused(
            reason=without_key(told(operation, ending, key), key),
            shared=without_key(told_shared(operation, ending), key),
        )
    except Exception as ending:
        del room
        sys.stderr.write(without_key(traceback.format_exc(), key))
        answer = Refused(
            reason=without_key(told(operation, ending, key), key),
            shared=without_key(told_shared(operation, ending), key),
        )
    (folder / ANSWER_FILE).write_bytes(FETCHER_ANSWER.dump_json(answer))


def answered_apart[Answer](
    operation: Operation,
    answers: TypeAdapter[Answer],
    key: SecretStr | None,
    limit: float = math.inf,
    given_up: Event | None = None,
) -> Answer:
    # The answer of the fetcher to an operation, started in a session of its own with the key
    # of the RSSHub instance, and ended with all of it at its limit or the shorter one given, or
    # as soon as whoever asked for it gives it up. Whatever ends it without an answer, or with
    # one that is not what was asked for, is refused as the address it was given.
    given = {KEY_VARIABLE: key.get_secret_value()} if key else {}
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        (folder / COMMAND_FILE).write_bytes(OPERATION.dump_json(operation))
        command = [*FETCHER, directory]
        with lineage.started_in_own_session(command, FETCHER_TAKES, given) as fetcher:
            status = lineage.ended_within(fetcher, min(limit, FETCHER_LIMIT_SECONDS), given_up)
        if status is None:
            said = OVERDUE_SOURCE.format(source=operation.address)
            raise UnreadableFeed(refusal(operation, said))
        unanswered = UNANSWERED.format(source=operation.address, status=status)
        if status != 0:
            raise UnreadableFeed(refusal(operation, unanswered))
        try:
            return answers.validate_json((folder / ANSWER_FILE).read_bytes())
        except (OSError, ValidationError) as failure:
            raise UnreadableFeed(refusal(operation, unanswered)) from failure


class PageBusy(UnreadableFeed):
    # No request to the site failed. The poller can try again soon.
    pass


@contextmanager
def available(slots: BoundedSemaphore, given_up: Event | None) -> Iterator[None]:
    # Keep the server's worker threads available to ordinary reading requests.
    if not slots.acquire(timeout=0.25):
        raise PageBusy("too many pages are being checked; try again shortly")
    try:
        if given_up is not None and given_up.is_set():
            raise UnreadableFeed("page preview cancelled")
        yield
    finally:
        slots.release()


def preview_page(
    address: str,
    rule: PageRule | None = None,
    *,
    browser: Path | None = None,
    dynamic: bool = False,
    given_up: Event | None = None,
    preview: bool = True,
    limit: float = math.inf,
) -> PagePreview:
    site = page_link(address, "")
    if not site:
        raise UnreadableFeed("give a public web address")
    if rule is not None:
        rule.check_selectors()
    rendered = None
    # The renderer runs under its own confinement before the parser applies its
    # lower memory ceiling. No page operation receives the RSSHub key.
    render = rule.dynamic if rule is not None else dynamic
    if render:
        if browser is None:
            raise UnreadableFeed("a browser is needed to read this page")
        with available(BROWSER_SLOTS, given_up):
            site, rendered = pageview.dynamic_page(site, browser, given_up)
    with available(PAGE_SLOTS, given_up):
        operation = Page(address=site, rule=rule, rendered=rendered, preview=preview)
        match answered_apart(operation, PAGE_ANSWER, None, limit=limit, given_up=given_up):
            case Previewed(page=page):
                return page
            case Refused(reason=reason, shared=shared):
                raise UnreadableFeed(reason, shared)


def read_page(
    address: str,
    rule: PageRule,
    *,
    browser: Path | None = None,
    limit: float = math.inf,
    given_up: Event | None = None,
) -> Changed:
    page = preview_page(
        address, rule, browser=browser, preview=False, limit=limit, given_up=given_up
    )
    if page.feed is None:
        raise UnreadableFeed("no articles found on the page")
    return Changed(feed=page.feed, validators=Validators())


def polled_apart(
    address: str,
    validators: Validators,
    rsshub: str,
    key: SecretStr | None = None,
    routes: RoutesAsked = RoutesAsked.NAMING_NO_HOST,
) -> Fetched:
    # One poll of a feed by the fetcher, from where it stopped: a route is asked of the RSSHub
    # instance given at the time of the poll, with its key, where it is one of the routes given.
    # Whatever ends it without the feed is raised as an UnreadableFeed, a failure of the
    # connection among them.
    operation = Poll(address=address, validators=validators, rsshub=rsshub, routes=routes)
    match answered_apart(operation, POLL_ANSWER, key):
        case Polled(fetched=fetched):
            return fetched
        case Refused(reason=reason, shared=shared):
            raise UnreadableFeed(reason, shared)


def discovered_apart(
    address: str,
    rsshub: str,
    key: SecretStr | None = None,
    routes: RoutesAsked = RoutesAsked.NAMING_NO_HOST,
    limit: float = math.inf,
    given_up: Event | None = None,
) -> Discovered:
    # The feed an address a reader gave leads to, found by the fetcher among the routes given,
    # within the time given and until whoever asked gives it up. Whatever ends it without a
    # feed is raised as an UnreadableFeed that tells what to give instead.
    operation = Discovery(address=address, rsshub=rsshub, routes=routes)
    match answered_apart(operation, DISCOVERY_ANSWER, key, limit, given_up):
        case Found(discovered=discovered):
            return discovered
        case Refused(reason=reason, shared=shared):
            raise UnreadableFeed(reason, shared)


if __name__ == "__main__":
    main()
