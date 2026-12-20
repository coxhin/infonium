import json
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

# The addresses of the app, as web/src/links.ts reads them into places and writes places back
# (docs/reference.md, "Spaces and addresses"). The module is the app's own, compiled by the
# compiler the app is built with and run by node, no browser and no build: one node answers every
# judgment here, a line of questions at a time.
WEB = Path(__file__).parent.parent / "web"
ANSWERER = """
const { readFileSync } = require("fs");
const { createInterface } = require("readline");
const { transpileModule } = require("typescript");
const compilerOptions = { module: "commonjs", target: "es2022" };
const compiled = transpileModule(readFileSync("src/links.ts", "utf8"), { compilerOptions });
const links = {};
new Function("exports", "require", compiled.outputText)(links, require);
const asked = (key, value) => (value === null ? undefined : value);
const told = (key, value) => (value === undefined ? null : value);
createInterface({ input: process.stdin }).on("line", (line) => {
  const { read, written, linked } = JSON.parse(line, asked);
  const answer = {
    read: (read ?? []).map((link) => links.addressOf(link)),
    written: (written ?? []).map((address) => links.addressLink(address)),
    linked: (linked ?? []).map((link) => links.linkedItem(link)),
  };
  console.log(JSON.stringify(answer, told));
});
"""
EXAMPLES = settings(max_examples=60, suppress_health_check=[HealthCheck.function_scoped_fixture])

type Address = dict[str, Any]

# Ids as the service writes them: an item's and a subscription's 64 hexadecimal digits, a note's
# and a folder's 32.
ITEM = "48af1e00729926a643d3796c66a85f3234b76ba9de3af7bc9142f499713e0fc2"
SUBSCRIPTION = "0b5c9a51f2f3a3d4e7a1c6b2d9e8f7a6b5c4d3e2f1a0b9c8d7e6f5a4b3c2d1e0"
NOTE = "5f0c2a9e8d7b6c5a4f3e2d1c0b9a8f7e"
FOLDER = "c0ffee00c0ffee00c0ffee00c0ffee00"
NOTHING_OPEN: Address = {"page": "read", "place": {"kind": "none"}}
SETTINGS_GROUPS = ["interface", "reading", "models", "account", "plugins", "invites"]


def read_place(place: dict[str, Any]) -> Address:
    return {"page": "read", "place": place}


def scope(page: str, scope: dict[str, Any]) -> Address:
    return {"page": page, "place": {"kind": "scope", "scope": scope}}


def own(page: str) -> Address:
    # A space at its own address, which names no scope: on a phone the tab's first layer.
    return {"page": page, "place": {"kind": "none"}}


# Every address the reference's table under "Spaces and addresses" lists, and the place it
# opens. The notes and the subscriptions space have an address of their own, as the reading space
# has, and their scope of every note or subscription one beside it, as the reading space's 全部.
PLAN = {
    f"#/items/{ITEM}": read_place({"kind": "item", "itemId": ITEM, "revision": None}),
    f"#/items/{ITEM}/revisions/3": read_place({"kind": "item", "itemId": ITEM, "revision": 3}),
    "#/read": NOTHING_OPEN,
    "#/read/new": scope("read", {"kind": "new"}),
    "#/read/all": scope("read", {"kind": "all"}),
    "#/read/later": scope("read", {"kind": "later"}),
    "#/read/unfiled": scope("read", {"kind": "unfiled"}),
    "#/read/archive": scope("read", {"kind": "archive"}),
    "#/read/trash": scope("read", {"kind": "trash"}),
    f"#/read/folders/{FOLDER}": scope("read", {"kind": "folder", "folderId": FOLDER}),
    f"#/read/subscriptions/{SUBSCRIPTION}": scope(
        "read", {"kind": "subscription", "subscriptionId": SUBSCRIPTION}
    ),
    f"#/read/subscriptions/{SUBSCRIPTION}/new": read_place(
        {"kind": "fresh", "subscriptionId": SUBSCRIPTION}
    ),
    "#/notes": own("notes"),
    "#/notes/all": scope("notes", {"kind": "all"}),
    f"#/notes/{NOTE}": {"page": "notes", "place": {"kind": "note", "noteId": NOTE}},
    "#/notes/pinned": scope("notes", {"kind": "pinned"}),
    "#/notes/recent": scope("notes", {"kind": "recent"}),
    "#/notes/unfiled": scope("notes", {"kind": "unfiled"}),
    "#/notes/uncited": scope("notes", {"kind": "uncited"}),
    f"#/notes/folders/{FOLDER}": scope("notes", {"kind": "folder", "folderId": FOLDER}),
    "#/subscriptions": own("subscriptions"),
    "#/subscriptions/all": scope("subscriptions", {"kind": "all"}),
    f"#/subscriptions/{SUBSCRIPTION}": {
        "page": "subscriptions",
        "place": {"kind": "subscription", "subscriptionId": SUBSCRIPTION},
    },
    "#/subscriptions/failed": scope("subscriptions", {"kind": "failed"}),
    "#/subscriptions/paused": scope("subscriptions", {"kind": "paused"}),
    "#/subscriptions/unfiled": scope("subscriptions", {"kind": "unfiled"}),
    f"#/subscriptions/folders/{FOLDER}": scope(
        "subscriptions", {"kind": "folder", "folderId": FOLDER}
    ),
    "#/settings": {"page": "settings", "group": None},
} | {f"#/settings/{group}": {"page": "settings", "group": group} for group in SETTINGS_GROUPS}

# Addresses the app does not write: none of a space's words where one stands, an id where none
# may, an id that is not lowercase hexadecimal, a revision that is not counted from 1, a part too
# many or too few, and what is not an address of the app at all.
UNKNOWN = [
    "",
    "#",
    "#/",
    "#/nothing",
    f"#items/{ITEM}",
    f"/items/{ITEM}",
    "#/items",
    "#/items/",
    f"#/items/{ITEM.upper()}",
    f"#/items/{ITEM}/",
    f"#/items/{ITEM}/revisions",
    f"#/items/{ITEM}/revisions/0",
    f"#/items/{ITEM}/revisions/01",
    f"#/items/{ITEM}/revisions/3/more",
    "#/read/",
    "#/read/everything",
    "#/read/all/more",
    "#/read/trash/new",
    "#/read/folders",
    f"#/read/folders/{FOLDER}/new",
    f"#/read/subscriptions/{SUBSCRIPTION}/old",
    f"#/read/{ITEM}",
    "#/notes/",
    "#/notes/all/more",
    "#/notes/failed",
    "#/notes/folders",
    f"#/notes/{NOTE}/more",
    f"#/notes/folders/{FOLDER}/{NOTE}",
    "#/subscriptions/all/more",
    "#/subscriptions/pinned",
    f"#/subscriptions/{SUBSCRIPTION}/new",
    "#/settings/",
    "#/settings/nothing",
    "#/settings/interface/more",
]

# The words of the app's addresses and some that are none of them, ids among them; the parts of
# the addresses tried below, after the head of one of the app's or none.
WORDS = [
    *("items", "read", "notes", "subscriptions", "settings", "folders", "revisions"),
    *("new", "all", "unfiled", "pinned", "recent", "uncited", "failed", "paused"),
    *("later", "archive", "trash"),
    *SETTINGS_GROUPS,
    *("", "0", "1", "12", "01", "beef", "BEEF", "x", "新"),
]
HEADS = [
    [],
    ["items"],
    ["items", ITEM],
    ["items", ITEM, "revisions"],
    ["read"],
    ["read", "folders"],
    ["read", "subscriptions", SUBSCRIPTION],
    ["notes"],
    ["notes", "folders"],
    ["subscriptions"],
    ["subscriptions", "folders"],
    ["settings"],
]
ids = st.text(alphabet="0123456789abcdef", min_size=1, max_size=64)
parts = st.sampled_from(WORDS) | ids | st.integers(min_value=0, max_value=12).map(str)
links = st.builds(
    lambda head, rest: "#/" + "/".join([*head, *rest]),
    st.sampled_from(HEADS),
    st.lists(parts, max_size=3),
) | st.text(max_size=12)

read_scopes = (
    st.sampled_from(
        [{"kind": kind} for kind in ("all", "new", "later", "unfiled", "archive", "trash")]
    )
    | ids.map(lambda id: {"kind": "folder", "folderId": id})
    | ids.map(lambda id: {"kind": "subscription", "subscriptionId": id})
)
read_places = (
    st.just({"kind": "none"})
    | read_scopes.map(lambda chosen: {"kind": "scope", "scope": chosen})
    | ids.map(lambda id: {"kind": "fresh", "subscriptionId": id})
    | st.builds(
        lambda id, revision: {"kind": "item", "itemId": id, "revision": revision},
        ids,
        st.none() | st.integers(min_value=1, max_value=10**9),
    )
)


def space_places(words: list[str], opened: str, key: str) -> st.SearchStrategy[dict[str, Any]]:
    scopes = st.sampled_from([{"kind": word} for word in ["all", *words]]) | ids.map(
        lambda id: {"kind": "folder", "folderId": id}
    )
    return (
        st.just({"kind": "none"})
        | scopes.map(lambda chosen: {"kind": "scope", "scope": chosen})
        | ids.map(lambda id: {"kind": opened, key: id})
    )


addresses = (
    read_places.map(lambda place: {"page": "read", "place": place})
    | space_places(["pinned", "recent", "unfiled", "uncited"], "note", "noteId").map(
        lambda place: {"page": "notes", "place": place}
    )
    | space_places(["failed", "paused", "unfiled"], "subscription", "subscriptionId").map(
        lambda place: {"page": "subscriptions", "place": place}
    )
    | st.sampled_from([None, *SETTINGS_GROUPS]).map(
        lambda group: {"page": "settings", "group": group}
    )
)

# How an item's link was read before the spaces: the item and, where it names one, its revision.
ITEM_LINK_BEFORE = re.compile(r"#/items/([0-9a-f]+)(?:/revisions/([1-9][0-9]*))?")


def linked_before(link: str) -> dict[str, Any] | None:
    found = ITEM_LINK_BEFORE.fullmatch(link)
    if found is None:
        return None
    item, revision = found.groups()
    return {"itemId": item, "revision": None if revision is None else int(revision)}


class Links:
    def __init__(self, answerer: subprocess.Popen[str]) -> None:
        self.answerer = answerer

    def ask(self, **questions: list[Any]) -> dict[str, list[Any]]:
        assert self.answerer.stdin is not None and self.answerer.stdout is not None
        self.answerer.stdin.write(json.dumps(questions) + "\n")
        self.answerer.stdin.flush()
        answer: dict[str, list[Any]] = json.loads(self.answerer.stdout.readline())
        return answer

    def read(self, *links: str) -> list[Address]:
        return self.ask(read=list(links))["read"]

    def written(self, *places: Address) -> list[str]:
        return self.ask(written=list(places))["written"]


@pytest.fixture(scope="module")
def app_links() -> Iterator[Links]:
    node = shutil.which("node")
    if node is None or not (WEB / "node_modules" / "typescript").exists():
        pytest.skip("node or the app's own packages not found: run make install")
    with subprocess.Popen(
        [node, "-e", ANSWERER],
        cwd=WEB,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as answerer:
        yield Links(answerer)
        assert answerer.stdin is not None
        answerer.stdin.close()


def test_every_address_of_the_plan_opens_its_place_and_is_written_as_it_stands(
    app_links: Links,
) -> None:
    assert app_links.read(*PLAN) == list(PLAN.values())
    assert app_links.written(*PLAN.values()) == list(PLAN)


def test_an_address_the_app_does_not_write_opens_the_reading_space_with_nothing_open(
    app_links: Links,
) -> None:
    assert app_links.read(*UNKNOWN) == [NOTHING_OPEN] * len(UNKNOWN)


@EXAMPLES
@given(places=st.lists(addresses, min_size=1, max_size=40))
def test_every_place_is_written_as_an_address_that_opens_it(
    app_links: Links, places: list[Address]
) -> None:
    assert app_links.read(*app_links.written(*places)) == places


@EXAMPLES
@given(tried=st.lists(links, min_size=1, max_size=40))
def test_what_an_address_opens_is_written_as_an_address_that_opens_the_same(
    app_links: Links, tried: list[str]
) -> None:
    opened = app_links.read(*tried)
    assert app_links.read(*app_links.written(*opened)) == opened


@EXAMPLES
@given(tried=st.lists(links, min_size=1, max_size=40))
def test_a_link_opens_the_item_it_opened_before_the_spaces(
    app_links: Links, tried: list[str]
) -> None:
    assert app_links.ask(linked=tried)["linked"] == [linked_before(link) for link in tried]
