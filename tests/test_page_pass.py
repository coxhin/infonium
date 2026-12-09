import base64
import json
import logging
import math
import re
import stat
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from infonium import api
from infonium.accesslog import ACCESS_LOGGER
from infonium.library import LOCAL_OWNER
from infonium.pagepass import (
    KEY_BYTES,
    KEY_FILE,
    PASS_LASTS,
    PassRefusal,
    issued_pass,
    pass_key,
)
from tests.service import App, as_owner, new_owner

# A kept page is opened by a pass in its address, which the page's blocks give: signed by the
# library's key, for an owner, an item and the origin of the app that may show it, for a day.
APP_ORIGIN = "http://testserver"
BLOCKS_PATH = "/api/items/{item_id}/page/blocks"
HOUR = timedelta(hours=1)
# How many requests make the key at once, where none is made yet.
TOGETHER = 16
# The length of the key, as the reference gives it: 32 random bytes.
KEY_LENGTH = 32


def blocks_of(app: App, item_id: str, origin: str = APP_ORIGIN) -> dict[str, object]:
    answer = app.client.get(BLOCKS_PATH.format(item_id=item_id), params={"origin": origin})
    assert answer.status_code == HTTPStatus.OK, f"the page's blocks were not given: {answer.text}"
    placing: dict[str, object] = answer.json()
    return placing


def pass_of(address: str) -> str:
    [given] = parse_qs(urlsplit(address).query)[api.PASS_PARAMETER]
    return given


def fields_of(given: str) -> dict[str, object]:
    fields = given.partition(".")[0]
    decoded: dict[str, object] = json.loads(
        base64.urlsafe_b64decode(fields + "=" * (-len(fields) % 4))
    )
    return decoded


def hour_a_pass_ends(given_at: datetime) -> int:
    # Which hour a pass given at that moment ends on, a day later, rounded up.
    return math.ceil((given_at + PASS_LASTS).timestamp() / HOUR.total_seconds())


def without_end(address: str) -> tuple[str, dict[str, object]]:
    fields = fields_of(pass_of(address))
    return urlsplit(address).path, {name: value for name, value in fields.items() if name != "ends"}


def address_with(item_id: str, given: str) -> str:
    return f"{api.PAGE_PATH.format(item_id=item_id)}?{api.PASS_PARAMETER}={given}"


def refused_for(app: App, address: str) -> str:
    # Why the page at the address was refused, which says nothing of the page.
    answer = app.client.get(address)
    assert answer.status_code == HTTPStatus.FORBIDDEN, (
        f"{address} was answered {answer.status_code}, not refused"
    )
    detail: str = answer.json()["detail"]
    return detail


def test_the_pages_blocks_give_an_address_whose_pass_opens_the_page_for_a_day(app: App) -> None:
    item_id = app.read("/reader")
    before = datetime.now(UTC)
    address = str(blocks_of(app, item_id)["address"])
    assert urlsplit(address).path == api.PAGE_PATH.format(item_id=item_id), (
        f"the page's address is {address}"
    )
    fields = fields_of(pass_of(address))
    assert {key: fields[key] for key in ("owner", "item", "origin")} == {
        "owner": LOCAL_OWNER,
        "item": item_id,
        "origin": APP_ORIGIN,
    }, f"the pass names {fields}"
    ends = datetime.fromtimestamp(int(str(fields["ends"])), UTC)
    assert ends.timestamp() % HOUR.total_seconds() == 0, f"the pass ends at {ends}, off the hour"
    assert before + PASS_LASTS <= ends <= datetime.now(UTC) + PASS_LASTS + HOUR, (
        f"a pass given at {before} ends at {ends}"
    )
    again = str(blocks_of(app, item_id)["address"])
    if hour_a_pass_ends(before) == hour_a_pass_ends(datetime.now(UTC)):
        assert again == address, "the address changes within the hour"
    else:
        # An hour began between the two: their passes end an hour apart, and are alike else.
        assert without_end(again) == without_end(address), f"{again} is not {address} an hour on"
    page = app.client.get(address)
    assert page.status_code == HTTPStatus.OK, f"the pass did not open the page: {page.text}"
    policy = page.headers["content-security-policy"]
    assert policy.endswith(f"frame-ancestors {APP_ORIGIN}"), f"the page is served under {policy}"
    head = app.client.head(address)
    assert (head.status_code, head.content) == (HTTPStatus.OK, b""), "HEAD of the page fails"
    assert head.headers["content-security-policy"] == policy, "HEAD tells another policy"


def test_the_app_names_its_own_origin_and_nothing_else(app: App) -> None:
    item_id = app.read("/reader")
    for given, named in (
        ("HTTPS://Infonium.Test:443", "https://infonium.test"),
        ("http://127.0.0.1:5891/", "http://127.0.0.1:5891"),
        ("http://[::1]:8080", "http://[::1]:8080"),
    ):
        address = str(blocks_of(app, item_id, given)["address"])
        assert fields_of(pass_of(address))["origin"] == named, f"{given} is named otherwise"
        policy = app.client.get(address).headers["content-security-policy"]
        assert policy.endswith(f"frame-ancestors {named}"), f"{given} frames the page as {policy}"
    for given in (
        "",
        "null",
        "infonium.test",
        "javascript:alert(1)",
        "ftp://infonium.test",
        "https://infonium.test/app",
        "https://infonium.test?q",
        "https://infonium.test:99999",
        "https://infonium.test; script-src *",
        "https://a.test https://b.test",
        # The long s and the dotted capital I, which a pattern of Unicode takes for s and i.
        "https://example\u017f.test",
        "https://\u0130nfonium.test",
    ):
        answer = app.client.get(BLOCKS_PATH.format(item_id=item_id), params={"origin": given})
        assert answer.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, (
            f"the origin {given!r} was taken: {answer.status_code}"
        )
    answer = app.client.get(BLOCKS_PATH.format(item_id=item_id))
    assert answer.status_code == HTTPStatus.UNPROCESSABLE_ENTITY, "no origin was asked for"


def test_a_pass_that_is_missing_forged_ended_or_for_another_item_is_refused(app: App) -> None:
    item_id, other_id = app.read("/reader"), app.read("/revised")
    given = pass_of(str(blocks_of(app, item_id)["address"]))
    key = pass_key(app.store.directory)
    fields, signature = given.split(".")
    flipped = signature[:-1] + ("A" if signature[-1] != "A" else "B")
    another_item = base64.urlsafe_b64encode(
        json.dumps({**fields_of(given), "item": other_id}).encode()
    ).decode()
    now = datetime.now(UTC)
    refusals = {
        api.PAGE_PATH.format(item_id=item_id): PassRefusal.MISSING,
        address_with(item_id, ""): PassRefusal.FORGED,
        address_with(item_id, "x"): PassRefusal.FORGED,
        address_with(item_id, f"{fields}.{flipped}"): PassRefusal.FORGED,
        address_with(item_id, f"{another_item.rstrip('=')}.{signature}"): PassRefusal.FORGED,
        address_with(
            item_id, issued_pass(bytes(KEY_BYTES), LOCAL_OWNER, item_id, APP_ORIGIN, now)
        ): PassRefusal.FORGED,
        address_with(
            item_id, issued_pass(key, LOCAL_OWNER, item_id, APP_ORIGIN, now - PASS_LASTS - HOUR)
        ): PassRefusal.ENDED,
        address_with(other_id, given): PassRefusal.ANOTHER_PAGE,
    }
    for address, refusal in refusals.items():
        assert refused_for(app, address) == refusal, f"{address} was refused otherwise"
    assert app.client.get(address_with(item_id, given)).status_code == HTTPStatus.OK, (
        "the pass that was given does not open the page"
    )


def test_a_pass_of_an_owner_who_does_not_hold_the_page_is_refused(app: App) -> None:
    item_id = app.read("/reader")
    other = new_owner()
    key = pass_key(app.store.directory)
    theirs = issued_pass(key, other, item_id, APP_ORIGIN, datetime.now(UTC))
    assert refused_for(app, address_with(item_id, theirs)) == PassRefusal.NOT_HELD
    with as_owner(other):
        answer = app.client.get(BLOCKS_PATH.format(item_id=item_id), params={"origin": APP_ORIGIN})
    assert answer.status_code == HTTPStatus.NOT_FOUND, (
        f"an owner who does not hold the item was given its page: {answer.status_code}"
    )


def test_the_key_is_made_once_whole_and_its_owner_alone_reads_it(tmp_path: Path) -> None:
    with ThreadPoolExecutor(TOGETHER) as pool:
        keys = set(pool.map(lambda _: pass_key(tmp_path), range(TOGETHER)))
    held = tmp_path / KEY_FILE
    assert len(keys) == 1 and keys == {held.read_bytes()}, "the key was made more than once"
    assert len(held.read_bytes()) == KEY_LENGTH, f"the key is not {KEY_LENGTH} bytes"
    assert stat.S_IMODE(held.stat().st_mode) == 0o600, f"the key's mode is {held.stat().st_mode:o}"
    assert sorted(path.name for path in tmp_path.iterdir()) == [KEY_FILE], "a draft of it is left"
    held.write_bytes(bytes(KEY_BYTES - 1))
    with pytest.raises(ValueError, match="bytes"):
        pass_key(tmp_path)


def test_the_servers_line_of_a_page_asked_for_holds_no_pass(
    app: App, caplog: pytest.LogCaptureFixture
) -> None:
    # As uvicorn writes it, over a real connection: the address a page was asked at, with the
    # parameter that carried the pass, first or after another, and the one word hidden where the
    # pass stood, up to the space that ends the address.
    item_id = app.read("/reader")
    address = str(blocks_of(app, item_id)["address"])
    given = pass_of(address)
    addresses = [address, f"{urlsplit(address).path}?from=list&{api.PASS_PARAMETER}={given}"]
    access = logging.getLogger(ACCESS_LOGGER)
    with app.served() as served, caplog.at_level(logging.INFO, logger=ACCESS_LOGGER):
        access.addHandler(caplog.handler)
        try:
            answers = [served.get(asked) for asked in addresses]
        finally:
            access.removeHandler(caplog.handler)
    assert [answer.status_code for answer in answers] == [HTTPStatus.OK] * len(addresses), (
        f"the pages were not served: {[answer.text for answer in answers]}"
    )
    lines = [record.getMessage() for record in caplog.records if record.name == ACCESS_LOGGER]
    held = [re.findall(rf"[?&]{api.PASS_PARAMETER}=([^ &]*)", line) for line in lines]
    assert all(given not in line for line in lines) and held == [["hidden"]] * len(addresses), (
        f"the server's lines of the pages asked for are {lines!r}"
    )
