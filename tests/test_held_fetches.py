import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import ada_url
import httpx
import pytest
from yt_dlp.networking import common as networking_common
from yt_dlp.networking.exceptions import RequestError

from infonium import egress, media
from infonium.document import UnreadableSource
from infonium.library import LOCAL_OWNER
from infonium.reasons import told_reason
from infonium.subscriptions import program, route_hosts
from infonium.subscriptions.discovery import (
    ADMIN_ROUTES,
    AdminsRoute,
    Discovered,
    RoutesAsked,
    checked_route,
    discovered_feed,
    named_channel,
    polled_route,
    rsshub_instance,
)
from infonium.subscriptions.feed import UnreadableFeed
from infonium.subscriptions.fetcher import Fetched, Validators, fetched_feed
from infonium.subscriptions.program import Discovery, Poll
from infonium.subscriptions.subscription import routes_asked_by
from tests.feed_server import RSSHUB_ERROR
from tests.feed_sites import HTML, FeedSites, answered, failing, kind_of
from tests.feed_sites import Answer as FeedAnswer
from tests.feed_sites import moved as moved_feed
from tests.public_sites import Answer, PublicSite, moved

# The places, beside the reading of a link (test_intake) and a page's pictures
# (test_webpictures), where infonium fetches an address a reader gave or one a source led to:
# yt-dlp for a media page and for a channel named by its handle, a poll of a feed, a discovery,
# and a route of RSSHub. Each is refused an address on this machine, one of a home network, and
# a public site that redirects to one, as egress judges them; the reader is told so of the
# address they gave, and of no other.

LOOPBACK = "127.0.0.1"
HOME_NETWORK = "192.168.0.1"
REDIRECTED_TO = "http://10.1.2.3/feed.xml"
# Where a site's name leads, in the stand-in's lookup: to this machine, to a home network, or to
# a public site that redirects to a home network.
LED_OFF = ("to this machine", "to a home network", "through a redirect")
NOT_PUBLIC = "{address} leads to an address that is not on the public internet"
GIVE_INSTEAD = "; give the address of a feed, or a route of RSSHub as rsshub://<route>, instead"
RSSHUB = "https://rsshub.test"
RSS_KIND = "application/rss+xml"
FEED = (
    b'<?xml version="1.0"?><rss version="2.0"><channel><title>Night trains</title>'
    b"<item><title>The north line</title><link>https://blog.test/p/1</link></item>"
    b"</channel></rss>"
)


def led_off(site: PublicSite, host: str, path: str, how: str) -> None:
    match how:
        case "to this machine":
            site.names[host] = (LOOPBACK,)
        case "to a home network":
            site.names[host] = (HOME_NETWORK,)
        case "through a redirect":
            site.public_names.add(host)
            site.answers[path] = moved(REDIRECTED_TO)


APPLE_PODCASTS = "podcasts.apple.com"
EPISODE_PATH = "/us/podcast/night-trains/id1000"
EPISODE = f"http://{APPLE_PODCASTS}{EPISODE_PATH}?i=2000"


@pytest.mark.enable_socket
@pytest.mark.parametrize("how", LED_OFF)
def test_yt_dlp_is_refused_a_media_page_that_leads_off_the_public_internet(
    public_site: PublicSite, tmp_path: Path, how: str
) -> None:
    led_off(public_site, APPLE_PODCASTS, EPISODE_PATH, how)
    with pytest.raises(UnreadableSource) as refused:
        media.page_fetch(EPISODE, tmp_path)
    expected = f"{EPISODE} leads to an address that is not on the public internet"
    assert str(refused.value) == expected, (
        f"a media page whose site leads {how} was refused as {refused.value!r}"
    )
    heard = {address for address, _ in public_site.heard}
    assert heard <= {f"{APPLE_PODCASTS}{EPISODE_PATH}"}, (
        f"a media page whose site leads {how} had the site asked for {heard}"
    )


# E8: a media page whose site's name has no address is told by the host the proxy did not reach
# and why, not by what yt-dlp makes of the proxy's refusal.
NO_ADDRESS = "[Errno -2] Name or service not known"


@pytest.mark.enable_socket
def test_a_media_page_whose_host_is_not_reached_is_told_by_the_host_and_why(
    public_site: PublicSite, tmp_path: Path
) -> None:
    with pytest.raises(UnreadableSource) as refused:
        media.page_fetch(EPISODE, tmp_path)
    told = str(refused.value)
    unreached = f"{APPLE_PODCASTS} could not be reached on port 80 ({NO_ADDRESS})"
    assert told == f"{EPISODE} could not be fetched: {unreached}", (
        f"a media page whose host has no address was told as {told!r}"
    )


# E9: yt-dlp runs only with its requests handler, which the hold was proven with. Its urllib
# handler, which yt-dlp falls back on, opens no ftp address itself, around the proxy, where a
# redirect leads it to one.
FTP_PATH = "/to-ftp"
URLLIB_FIRST = {"compat_opts": ["prefer-legacy-http-handler"], "socket_timeout": 1}


@pytest.mark.enable_socket
def test_yt_dlp_runs_only_with_its_requests_handler_and_opens_no_ftp_address_around_the_proxy(
    public_site: PublicSite,
) -> None:
    # yt-dlp keeps the handlers it installed with by their keys; its stubs do not name them.
    installed = networking_common._REQUEST_HANDLERS  # type: ignore[attr-defined]
    with pytest.MonkeyPatch.context() as patched:
        patched.delitem(installed, media.REQUESTS_HANDLER)
        with pytest.raises(media.UnheldRequests):
            media.HeldDownloader({}).close()
            pytest.fail("yt-dlp without its requests handler was run")
    with socket.create_server((LOOPBACK, 0)) as listener:
        listener.setblocking(False)
        ftp = f"ftp://{LOOPBACK}:{listener.getsockname()[1]}/recording.mp3"
        public_site.answers[FTP_PATH] = moved(ftp)
        with media.HeldDownloader(URLLIB_FIRST) as downloader, pytest.raises(RequestError):
            downloader.urlopen(f"http://news.test{FTP_PATH}")
        with pytest.raises(BlockingIOError):
            listener.accept()[0].close()
            pytest.fail(f"yt-dlp's urllib handler, redirected to {ftp}, connected to it")


YOUTUBE = "www.youtube.com"
HANDLE_PATH = "/@nighttrains"
HANDLE = f"http://{YOUTUBE}{HANDLE_PATH}"
# yt-dlp asks for a channel's page of videos at the address that names it by its handle.
VIDEOS_PATH = f"{HANDLE_PATH}/videos"


@pytest.mark.enable_socket
@pytest.mark.parametrize("how", LED_OFF)
def test_yt_dlp_is_refused_a_channel_whose_handle_leads_off_the_public_internet(
    public_site: PublicSite, how: str
) -> None:
    led_off(public_site, YOUTUBE, VIDEOS_PATH, how)
    with pytest.raises(egress.NotPublicAddress) as refused:
        found = named_channel(HANDLE)
        pytest.fail(f"a channel whose handle leads {how} was found as {found}")
    told = program.told(Discovery(address=HANDLE, rsshub=RSSHUB), refused.value, None)
    assert (
        told == f"{HANDLE} leads to an address that is not on the public internet{GIVE_INSTEAD}"
    ), f"a channel whose handle leads {how} was told as {told!r}"


FEED_PATH = "/feed.xml"
FEEDS_LED_OFF = {
    "to this machine": f"http://{LOOPBACK}:8750{FEED_PATH}",
    "to a home network": f"http://{HOME_NETWORK}{FEED_PATH}",
    "through a redirect": f"http://news.test{FEED_PATH}",
}


@pytest.mark.parametrize("how", LED_OFF)
def test_a_poll_is_refused_a_feed_that_leads_off_the_public_internet(
    public_site: PublicSite, how: str
) -> None:
    address = FEEDS_LED_OFF[how]
    public_site.answers[FEED_PATH] = moved(REDIRECTED_TO)
    with pytest.raises(egress.NotPublicAddress) as refused:
        polled = fetched_feed(address, Validators())
        pytest.fail(f"a feed that leads {how} was polled as {polled}")
    poll = Poll(address=address, validators=Validators(), rsshub=RSSHUB)
    told = program.told(poll, refused.value, None)
    assert told == f"{address} leads to an address that is not on the public internet", (
        f"a poll of a feed that leads {how} was told as {told!r}"
    )


@pytest.mark.parametrize("how", LED_OFF)
def test_a_discovery_is_refused_an_address_that_leads_off_the_public_internet(
    public_site: PublicSite, how: str
) -> None:
    address = FEEDS_LED_OFF[how]
    public_site.answers[FEED_PATH] = moved(REDIRECTED_TO)
    with pytest.raises(egress.NotPublicAddress) as refused:
        found = discovered_feed(address, RSSHUB)
        pytest.fail(f"an address that leads {how} was found at {found}")
    told = program.told(Discovery(address=address, rsshub=RSSHUB), refused.value, None)
    assert (
        told == f"{address} leads to an address that is not on the public internet{GIVE_INSTEAD}"
    ), f"a discovery of an address that leads {how} was told as {told!r}"
    assert not any(heard.startswith(httpx.URL(RSSHUB).host) for heard, _ in public_site.heard), (
        f"a discovery of an address that leads {how} went on to RSSHub"
    )


def test_a_feed_a_page_names_off_the_public_internet_is_passed_over_without_its_address(
    public_site: PublicSite,
) -> None:
    page = "http://news.test/"
    public_site.answers["/"] = Answer(
        headers={"content-type": "text/html"},
        body=(
            b'<html><head><link rel="alternate" type="application/rss+xml" '
            b'href="http://10.1.2.3/feed.xml"></head><body><p>Night trains</p></body></html>'
        ),
    )
    with pytest.raises(UnreadableFeed) as refused:
        found = discovered_feed(page, RSSHUB)
        pytest.fail(f"a page naming a feed off the public internet led to {found}")
    told = str(refused.value)
    passed_over = "(the first: it leads to an address that is not on the public internet)"
    assert f"{page} names feeds that cannot be read {passed_over}" in told, (
        f"a page naming a feed off the public internet was told as {told!r}"
    )
    assert "10.1.2.3" not in told, f"the feed off the public internet was named: {told!r}"


# A route of RSSHub: one that names a host off the public internet is not asked of the instance,
# nor is one that asks for the page of every posting; one the instance redirects is judged.
ROUTES_LED_OFF = {
    "to this machine": (
        "rsshub://rsshub/transform/html/http%3A%2F%2F127.0.0.1%3A8750%2Fv1%2Fmodels/item=article"
    ),
    "to a home network": "rsshub://mastodon/timeline/192.168.0.1",
    "through a redirect": "rsshub://night/trains",
}


def discovered(route: str, routes: RoutesAsked) -> Discovered:
    return discovered_feed(route, RSSHUB, None, routes)


def polled(route: str, routes: RoutesAsked) -> Fetched:
    return polled_route(route, Validators(), RSSHUB, None, routes)


STEPS: dict[str, Callable[[str, RoutesAsked], Discovered | Fetched]] = {
    "a discovery": discovered,
    "a poll": polled,
}


@pytest.fixture
def judged_instance(
    feed_sites: FeedSites, public_site: PublicSite, monkeypatch: pytest.MonkeyPatch
) -> FeedSites:
    # The instance of RSSHub answered by the stand-in sites, as it is reached without egress's
    # judgment; every other address judged as egress judges it.
    monkeypatch.setattr(egress, "public_transport", egress.PublicTransport)
    return feed_sites


@pytest.mark.parametrize("step", sorted(STEPS))
@pytest.mark.parametrize("how", LED_OFF)
def test_a_route_of_rsshub_that_leads_off_the_public_internet_is_refused(
    judged_instance: FeedSites, how: str, step: str
) -> None:
    route = ROUTES_LED_OFF[how]
    judged_instance.serve(f"{RSSHUB}/night/trains", moved_feed(REDIRECTED_TO, 302))
    with pytest.raises(egress.NotPublicAddress) as refused:
        made = STEPS[step](route, RoutesAsked.EVERY)
        pytest.fail(f"{step} of a route that leads {how} gave {made}")
    operation = (
        Discovery(address=route, rsshub=RSSHUB)
        if step == "a discovery"
        else Poll(address=route, validators=Validators(), rsshub=RSSHUB)
    )
    told = program.told(operation, refused.value, None)
    advice = GIVE_INSTEAD if step == "a discovery" else ""
    assert told == f"{route} leads to an address that is not on the public internet{advice}", (
        f"{step} of a route that leads {how} was told as {told!r}"
    )
    asked = judged_instance.asked()
    assert asked == ([f"{RSSHUB}/night/trains"] if how == "through a redirect" else []), (
        f"{step} of a route that leads {how} asked {asked}"
    )


@pytest.mark.parametrize("step", sorted(STEPS))
def test_a_route_that_asks_rsshub_for_the_page_of_every_posting_is_not_asked(
    judged_instance: FeedSites, step: str
) -> None:
    route = "rsshub://night/trains?mode=fulltext"
    judged_instance.serve(f"{RSSHUB}/night/trains?mode=fulltext", answered(FEED, kind_of(RSS_KIND)))
    with pytest.raises(UnreadableFeed) as refused:
        made = STEPS[step](route, RoutesAsked.EVERY)
        pytest.fail(f"{step} of a route in full text gave {made}")
    told = str(refused.value)
    assert told.startswith(f"{route} asks RSSHub for the page of every posting"), (
        f"{step} of a route in full text was told as {told!r}"
    )
    assert not judged_instance.asked(), f"{step} of a route in full text asked RSSHub"


# E4: the hosts a route names for RSSHub to fetch from, by the routes that take one, and the
# routes that name none, or only public ones. blog.test and social.test have a public address.
REFUSED_ROUTES = {
    "/rsshub/transform/html/http%3A%2F%2F127.0.0.1%2F/item=a": "127.0.0.1",
    "/rsshub/transform/json/HTTPS%3A%5C%5C192.168.0.1%2Fapi/item=a": "192.168.0.1",
    "/rsshub/transform/sitemap/https%253A%252F%252F10.1.2.3%252Fsitemap.xml": "10.1.2.3",
    "/rss/http:/blog.test@127.0.0.1/feed.xml": "127.0.0.1",
    "/discuz/x/https:/[::1]:8080/forum.php": "::1",
    "/mastodon/timeline/192.168.0.1": "192.168.0.1",
    "/mastodon/acct/someone@10.1.2.3/statuses": "10.1.2.3",
    "/misskey/users/notes/@someone@localhost": "localhost",
    "/fediverse/timeline/someone@192.168.1.20": "192.168.1.20",
    "/lemmy/trains@127.0.0.1": "127.0.0.1",
    "/lemmy/@192.168.0.1": "192.168.0.1",
    "/lemmy/%2540@127.0.0.1": "127.0.0.1",
    "/fediverse/timeline/%2540@127.0.0.1": "127.0.0.1",
    "/mastodon/acct/%2540@127.0.0.1/statuses": "127.0.0.1",
    "/gitlab/release/night/trains/10.1.2.3": "10.1.2.3",
    "/hexo/next/127.0.0.1:4000": "127.0.0.1",
    "/maccms/192.168.0.1": "192.168.0.1",
    "/javbus/genre/1?domain=nowhere.test": "www.nowhere.test",
    "/substack/127.0.0.1%23": "127.0.0.1",
    "/substack/%2F%2F192.168.0.1%2F": "192.168.0.1",
    "/substack/127.0.0.1%09%2F": "127.0.0.1",
    "/hexo/next/192.168.0.1.%23@": "192.168.0.1",
    "/notion/site/127.0.0.1.%23": "127.0.0.1",
}
PASSED_ROUTES = (
    "/bilibili/user/video/946974",
    "/youtube/user/@nighttrains",
    "/rsshub/transform/html/https%3A%2F%2Fblog.test%2Fposts/item=article",
    "/mastodon/acct/someone@social.test/statuses",
    "/misskey/users/notes/@someone@social.test",
    "/fediverse/timeline/someone@social.test",
    "/lemmy/trains@social.test",
    "/night/trains?limit=5",
)


@pytest.mark.parametrize("route", sorted(REFUSED_ROUTES))
def test_a_route_that_names_a_host_off_the_public_internet_is_refused_by_that_host(
    public_site: PublicSite, route: str
) -> None:
    public_site.names.update({"blog.test": ("93.184.215.14",), "social.test": ("93.184.215.15",)})
    refused = route_hosts.refused_host(route)
    assert refused == REFUSED_ROUTES[route], f"the route {route} was refused for {refused}"
    with pytest.raises(AdminsRoute):
        checked_route(f"rsshub:/{route}", routes_asked_by(ACCOUNT), route)
        pytest.fail(f"the route {route} names no host for another account")


@pytest.mark.parametrize("route", PASSED_ROUTES)
def test_a_route_that_names_no_host_off_the_public_internet_is_passed(
    public_site: PublicSite, route: str
) -> None:
    public_site.names.update({"blog.test": ("93.184.215.14",), "social.test": ("93.184.215.15",)})
    refused = route_hosts.refused_host(route)
    assert refused is None, f"the route {route} was refused for {refused}"


# E1: a backslash in a route, typed or escaped, reaches RSSHub escaped: its server reads a
# backslash in a path as a slash, so one written as it is would part the route there.
BACKSLASHED_ROUTES = ("rsshub://hexo%5Cnext%5C192.168.0.1", "rsshub://hexo\\next\\192.168.0.1")


@pytest.mark.parametrize("route", BACKSLASHED_ROUTES)
def test_a_backslash_in_a_route_reaches_rsshub_escaped(
    judged_instance: FeedSites, route: str
) -> None:
    with pytest.raises(UnreadableFeed):
        polled(route, RoutesAsked.EVERY)
    routed = [ada_url.URL(asked).pathname for asked in judged_instance.asked()]
    assert routed == ["/hexo%5Cnext%5C192.168.0.1"], (
        f"{route} reached RSSHub's server as the paths {routed}"
    )


# E4, E5: a request goes to the instance without egress's judgment only where it asks a route of
# the instance, under the instance's own path, that the instance may be asked: a route that
# leaves the instance's path, and one the instance redirects to that names a host off the public
# internet, are not asked of it. The instance's name leads to this machine, as the owner's does.
LEFT_ROUTES = {
    "out of the instance's path": (f"{RSSHUB}/rsshub", "rsshub://../night/trains", []),
    "through a redirect of the instance": (
        RSSHUB,
        "rsshub://night/trains",
        [f"{RSSHUB}/night/trains"],
    ),
}


@pytest.mark.parametrize("how", sorted(LEFT_ROUTES))
def test_the_instance_is_asked_unjudged_only_the_routes_it_may_be_asked(
    judged_instance: FeedSites, public_site: PublicSite, how: str
) -> None:
    instance, route, expected = LEFT_ROUTES[how]
    public_site.names[httpx.URL(RSSHUB).host] = (LOOPBACK,)
    judged_instance.serve(
        f"{RSSHUB}/night/trains", moved_feed("/mastodon/timeline/192.168.0.1", 302)
    )
    with pytest.raises(egress.NotPublicAddress):
        made = polled_route(route, Validators(), instance, None, RoutesAsked.EVERY)
        pytest.fail(f"a route {how} gave {made}")
    asked = judged_instance.asked()
    assert asked == expected, f"a route {how} had the instance asked {asked}"


# E3: a route that names a site's address, a public one among them, is asked of RSSHub for the
# admin alone; another account is refused it, at subscribing and at every poll, unasked.
ACCOUNT = "5c0e7d9a1b3f4e6a8c2d4f6b8a0c1e3d"
NAMING_ROUTE = "/mastodon/acct/someone@social.test/statuses"
ADMIN_ALONE = (
    "rsshub:/{route} names a site's address for RSSHub to fetch from, and only the admin may"
    " subscribe to a route of RSSHub that names one"
)


# A discovery advises a feed alone: another route that names a site's address is refused alike.
FEED_ALONE = "; give the address of a feed instead"


@pytest.mark.parametrize("step", sorted(STEPS))
def test_a_route_that_names_a_host_is_asked_of_rsshub_for_the_admin_alone(
    judged_instance: FeedSites, public_site: PublicSite, step: str
) -> None:
    public_site.names["social.test"] = ("93.184.215.15",)
    judged_instance.serve(f"{RSSHUB}{NAMING_ROUTE}", answered(FEED, kind_of(RSS_KIND)))
    route = f"rsshub:/{NAMING_ROUTE}"
    with pytest.raises(UnreadableFeed) as refused:
        made = STEPS[step](route, routes_asked_by(ACCOUNT))
        pytest.fail(f"{step} of {route} for an account gave {made}")
    told = str(refused.value)
    advice = FEED_ALONE if step == "a discovery" else ""
    assert told == ADMIN_ALONE.format(route=NAMING_ROUTE) + advice, (
        f"{step} of {route} for an account was told as {told!r}"
    )
    assert not judged_instance.asked(), f"{step} of {route} for an account asked RSSHub"
    STEPS[step](route, routes_asked_by(LOCAL_OWNER))
    asked = judged_instance.asked()
    assert asked == [f"{RSSHUB}{NAMING_ROUTE}"], f"{step} of {route} for the admin asked {asked}"


# E11: a failure of RSSHub, as the fetcher's process tells it, names the instance to the admin, and
# reaches another account without the instance's address, the setting that names it, or what
# RSSHub said of a host it fetched from.
FAILING_ROUTE = "/night/trains"
RSSHUB_SAID = "FetchError: request to http://10.1.2.3/timetable failed"
RSSHUB_FAILURES: dict[str, FeedAnswer] = {
    "not answering": failing(httpx.ConnectError, []),
    "failing the route": answered(
        RSSHUB_ERROR.format(message=RSSHUB_SAID, route=FAILING_ROUTE).encode(), kind_of(HTML), 503
    ),
}
SETTING_NAMES = "INFONIUM_"


def told_apart(operation: Discovery | Poll, ending: Exception) -> UnreadableFeed:
    # What the service raises of an operation that ended so in the fetcher's process.
    return UnreadableFeed(
        program.told(operation, ending, None), program.told_shared(operation, ending)
    )


@pytest.mark.parametrize("step", sorted(STEPS))
@pytest.mark.parametrize("failure", sorted(RSSHUB_FAILURES))
def test_a_failure_of_rsshub_reaches_an_account_without_the_instances_address(
    judged_instance: FeedSites, failure: str, step: str
) -> None:
    route = f"rsshub:/{FAILING_ROUTE}"
    judged_instance.serve(f"{RSSHUB}{FAILING_ROUTE}", RSSHUB_FAILURES[failure])
    with pytest.raises(UnreadableFeed) as refused:
        made = STEPS[step](route, routes_asked_by(ACCOUNT))
        pytest.fail(f"{step} of {route}, RSSHub {failure}, gave {made}")
    operation = (
        Discovery(address=route, rsshub=RSSHUB)
        if step == "a discovery"
        else Poll(address=route, validators=Validators(), rsshub=RSSHUB)
    )
    ended = told_apart(operation, refused.value)
    admin, account = told_reason(ended, LOCAL_OWNER), told_reason(ended, ACCOUNT)
    assert RSSHUB in admin, f"{step} of {route}, RSSHub {failure}, was told the admin as {admin!r}"
    withheld = (httpx.URL(RSSHUB).host, SETTING_NAMES, RSSHUB_SAID)
    assert all(named not in account for named in withheld), (
        f"{step} of {route}, RSSHub {failure}, was told another account as {account!r}"
    )


# Verify-egress major 1: another account is refused a route a part of which RSSHub would write
# where a site's host goes, before any name is looked up, so that a name that has an address
# off the public internet here is refused as one that names nothing is.
WRITTEN_OUT_NAMES = ("lan.test", "nowhere.test")
WRITTEN_OUT_ROUTE = "rsshub://bilibili/user/video/{name}%2F"
ROUTE_SHOWN = "<route>"


@pytest.mark.parametrize("step", sorted(STEPS))
def test_a_route_that_writes_out_a_host_is_refused_another_account_before_any_lookup(
    judged_instance: FeedSites,
    public_site: PublicSite,
    monkeypatch: pytest.MonkeyPatch,
    step: str,
) -> None:
    public_site.names["lan.test"] = (HOME_NETWORK,)
    looked_up: list[str] = []
    resolver = socket.getaddrinfo

    def recorded(host: str, *given: Any, **options: Any) -> list[Any]:
        looked_up.append(host)
        return resolver(host, *given, **options)

    monkeypatch.setattr(socket, "getaddrinfo", recorded)
    told = {}
    for name in WRITTEN_OUT_NAMES:
        route = WRITTEN_OUT_ROUTE.format(name=name)
        with pytest.raises(UnreadableFeed) as refused:
            made = STEPS[step](route, routes_asked_by(ACCOUNT))
            pytest.fail(f"{step} of {route} for an account gave {made}")
        told[name] = str(refused.value).replace(route, ROUTE_SHOWN)
    assert told["lan.test"] == told["nowhere.test"], (
        f"{step} told a name with a home network's address apart from one with none: {told}"
    )
    assert not looked_up, f"{step} for an account looked up {looked_up}"
    assert not judged_instance.asked(), f"{step} for an account asked RSSHub"


# Verify-egress major 2: the RSSHub instance's own address, typed or reached by a redirect, is
# judged for another account as any other address is, and is told as one off the public
# internet: only a request infonium makes of a route goes to the instance without judgment.
# The instance's name leads to this machine, as the owner's does, and so does another's.
AT_INSTANCE = "/mastodon/timeline/social.test"
BESIDE = "https://beside.test"
TYPED_OR_LED = {
    f"{RSSHUB}{AT_INSTANCE}": None,
    f"{BESIDE}{AT_INSTANCE}": None,
    "http://news.test/to-rsshub": f"{RSSHUB}{AT_INSTANCE}",
    "http://news.test/to-beside": f"{BESIDE}{AT_INSTANCE}",
}


def polled_feed(address: str, routes: RoutesAsked) -> Fetched:
    return fetched_feed(address, Validators(), rsshub_instance(RSSHUB, address, routes))


ADDRESS_STEPS: dict[str, Callable[[str, RoutesAsked], Discovered | Fetched]] = {
    "a discovery": discovered,
    "a poll": polled_feed,
}


@pytest.mark.parametrize("step", sorted(ADDRESS_STEPS))
def test_the_instances_own_address_reads_to_another_account_as_any_address_off_the_internet(
    judged_instance: FeedSites, public_site: PublicSite, step: str
) -> None:
    public_site.names.update(
        {
            httpx.URL(RSSHUB).host: (LOOPBACK,),
            httpx.URL(BESIDE).host: (LOOPBACK,),
            "social.test": ("93.184.215.15",),
        }
    )
    for address, led_to in TYPED_OR_LED.items():
        if led_to is not None:
            public_site.answers[httpx.URL(address).path] = moved(led_to)
        with pytest.raises(egress.NotPublicAddress) as refused:
            made = ADDRESS_STEPS[step](address, routes_asked_by(ACCOUNT))
            pytest.fail(f"{step} of {address} for an account gave {made}")
        operation = (
            Discovery(address=address, rsshub=RSSHUB)
            if step == "a discovery"
            else Poll(address=address, validators=Validators(), rsshub=RSSHUB)
        )
        told = told_reason(told_apart(operation, refused.value), ACCOUNT)
        advice = GIVE_INSTEAD if step == "a discovery" else ""
        assert told == f"{address} could not be reached{advice}", (
            f"{step} of {address} for an account was told as {told!r}"
        )
    assert not judged_instance.asked(), f"{step} for an account asked RSSHub"


# The instance at a public address, which egress lets a request reach: another account's address
# typed at it is checked as the route it asks, and refused where that route names a host, before
# the instance hears it.
PUBLIC_INSTANCE = "http://rsshub.test"
NAMING_AT_INSTANCE = ("/lemmy/trains@192.168.0.1", "/lemmy/@192.168.0.1")
PLAIN_AT_INSTANCE = "/night/trains"


def at_public_instance(step: str, address: str) -> Discovered | Fetched:
    routes = routes_asked_by(ACCOUNT)
    if step == "a discovery":
        return discovered_feed(address, PUBLIC_INSTANCE, None, routes)
    return fetched_feed(address, Validators(), rsshub_instance(PUBLIC_INSTANCE, address, routes))


@pytest.mark.parametrize("step", sorted(ADDRESS_STEPS))
def test_an_address_typed_at_an_instance_with_a_public_address_is_checked_as_its_route(
    judged_instance: FeedSites, public_site: PublicSite, step: str
) -> None:
    host = httpx.URL(PUBLIC_INSTANCE).host
    public_site.names[host] = ("93.184.215.30",)
    public_site.public_names.add(host)
    for route in NAMING_AT_INSTANCE:
        address = f"{PUBLIC_INSTANCE}{route}"
        public_site.reset()
        with pytest.raises(UnreadableFeed) as refused:
            made = at_public_instance(step, address)
            pytest.fail(f"{step} of {address} for an account gave {made}")
        assert str(refused.value).startswith(ADMIN_ROUTES.format(route=address)), (
            f"{step} of {address} for an account was refused as {refused.value}"
        )
        assert not public_site.asked(), f"{step} of {address} for an account asked the instance"
    public_site.reset()
    with pytest.raises(UnreadableFeed):
        at_public_instance(step, f"{PUBLIC_INSTANCE}{PLAIN_AT_INSTANCE}")
    assert public_site.asked() == [f"{host}{PLAIN_AT_INSTANCE}"], (
        f"{step} for an account did not ask the instance a route that names no host"
    )
