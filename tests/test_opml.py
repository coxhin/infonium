from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from xml.etree import ElementTree

import pytest

from infonium.subscriptions.discovery import Discovered, RoutesAsked
from tests.feed_standin import FeedStandin
from tests.foldering import folders_listed
from tests.service import App
from tests.subscribing import feed_address, listed, served_feed


def test_concurrent_imports_count_one_addition_and_keep_only_its_folder(
    start_app: Callable[..., App], feeds: FeedStandin, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both tabs have resolved the same feed before either of them can write.
    address = served_feed(feeds, "shared", [])
    both_found = Barrier(2, timeout=10)
    discover = feeds.discovered

    def held(address: str, rsshub: str, *, routes: RoutesAsked) -> Discovered:
        found = discover(address, rsshub, routes=routes)
        both_found.wait()
        return found

    monkeypatch.setattr(feeds, "discovered", held)
    app = start_app(poller=feeds.poller)

    def import_group(group: str) -> bool:
        response = app.client.post(
            "/api/subscriptions/opml", json={"address": address, "group": group}
        )
        assert response.status_code == 200
        added = response.json()
        assert isinstance(added, bool)
        return added

    groups = ["First", "Second"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(import_group, groups))
    assert sorted(results) == [False, True]
    (folder,) = folders_listed(app)
    (feed,) = listed(app)
    assert folder["name"] == groups[results.index(True)]
    assert feed["folder"] == folder["id"]
    # A retry can recognise the saved feed even though discovery would now time out alone.
    assert import_group("Third") is False
    assert folders_listed(app) == [folder]


def test_retry_creates_its_group_with_the_feed_and_exports_in_subscription_order(
    start_app: Callable[..., App], feeds: FeedStandin
) -> None:
    app = start_app(poller=feeds.poller)
    endpoint = "/api/subscriptions/opml"
    late = {"address": feed_address("late"), "group": "Later"}
    assert app.client.post(endpoint, json=late).status_code == 400
    assert folders_listed(app) == []

    for title, group in [("older", "Together"), ("alone", None), ("newer", "Together")]:
        address = served_feed(feeds, title, [], title=title)
        assert app.client.post(endpoint, json={"address": address, "group": group}).json() is True
        feeds.clock.advance(timedelta(seconds=1))
    served_feed(feeds, "late", [], title="Late")
    assert app.client.post(endpoint, json=late).json() is True
    root = ElementTree.fromstring(app.client.get(endpoint).content)
    assert [node.get("text") for node in root.findall("./body/outline")] == [
        "Later",
        "Together",
        "alone",
    ]
    assert [node.get("text") for node in root.findall("./body/outline/outline")] == [
        "Late",
        "newer",
        "older",
    ]
