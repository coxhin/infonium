import base64
import hashlib
import hmac
import math
import os
import re
import secrets
import tempfile
from contextlib import suppress
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, BaseModel
from pydantic_core import PydanticCustomError

# A kept page is served by a pass in its address, never by a session: the host it is served from
# may carry no login, and the frame the reader shows it in has an origin of its own, with which no
# cookie goes. A pass names the owner whose page it opens, the item, the origin of the app that
# shows the page, which alone may frame it, and when it ends. It is signed with HMAC-SHA256 under
# a key of the library's, a file of random bytes in the data directory that only its owner may
# read, made the first time a pass is made.
KEY_FILE = "page-pass.key"
KEY_BYTES = 32
SIGNED_WITH = hashlib.sha256
# A pass lasts a day, and ends on the hour after that, so that a page's address, and with it the
# browser's copy of the page, stays the same within an hour.
PASS_LASTS = timedelta(days=1)
HOUR_SECONDS = 3600
# A pass is its fields as JSON, then its signature, each in base64 for addresses, without the
# padding; the signature is of the first part as it is written. A signature of SHA-256 is 43
# letters so.
PARTS_APART = "."
PADDING = "="
PASS_SHAPE = re.compile(r"(?P<fields>[A-Za-z0-9_-]+)\.(?P<signature>[A-Za-z0-9_-]{43})")
# An origin as a browser names its own, scheme, host and a port other than the scheme's own,
# written in small letters: the address of the page host, and the app's that a pass names. A
# slash after it is no path. Its letters are ASCII alone, which a header can carry: in either
# case, a pattern of Unicode would take the long s (U+017F) for s and the dotted capital I
# (U+0130) for i.
NO_ORIGIN = "no_web_origin"
NOT_AN_ORIGIN = (
    "{given!r} is not the origin of a web site: give http:// or https:// and a host, with a port"
    " if need be, and no path, as https://orig.example.com"
)
ORIGIN_SHAPE = re.compile(
    r"(?P<scheme>https?)://(?P<host>[a-z0-9.-]+|\[[0-9a-f:.]+\])(?::(?P<port>[0-9]{1,5}))?/?",
    re.IGNORECASE | re.ASCII,
)
OWN_PORTS = {"http": 80, "https": 443}
LARGEST_PORT = 65535


def web_origin(given: str) -> str:
    shape = ORIGIN_SHAPE.fullmatch(given)
    port = None if shape is None or shape["port"] is None else int(shape["port"])
    if shape is None or (port is not None and not 0 < port <= LARGEST_PORT):
        raise PydanticCustomError(NO_ORIGIN, NOT_AN_ORIGIN.format(given=given))
    scheme = shape["scheme"].lower()
    named_port = "" if port in (None, OWN_PORTS[scheme]) else f":{port}"
    return f"{scheme}://{shape['host'].lower()}{named_port}"


WebOrigin = Annotated[str, AfterValidator(web_origin)]


class PassRefusal(StrEnum):
    # Why a page's pass is refused, in words that say nothing of the page.
    MISSING = "the page's address carries no pass"
    FORGED = "the page's pass is not one that infonium gave"
    ENDED = "the page's pass has ended"
    ANOTHER_PAGE = "the page's pass opens another page"
    NOT_HELD = "the page's pass is of an owner who does not hold the page"


class PassRefused(Exception):
    def __init__(self, refusal: PassRefusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


class PagePass(BaseModel):
    owner: str
    item: str
    origin: str
    # When the pass ends, in seconds since the epoch.
    ends: int


def pass_key(data_dir: Path) -> bytes:
    # The library's key, made where there is none yet: written whole into a file of its own, which
    # only its owner may read, and linked to the key's name, which fails where another request has
    # just made the key, whose key is then the one read; so that a key is never read before it is
    # whole, and never made twice.
    key = data_dir / KEY_FILE
    if not key.exists():
        descriptor, made = tempfile.mkstemp(dir=data_dir, prefix=f"{KEY_FILE}.")
        with os.fdopen(descriptor, "wb") as written:
            written.write(secrets.token_bytes(KEY_BYTES))
        try:
            with suppress(FileExistsError):
                os.link(made, key)
        finally:
            os.unlink(made)
    held = key.read_bytes()
    if len(held) != KEY_BYTES:
        raise ValueError(f"{key} holds {len(held)} bytes, not the {KEY_BYTES} of a page pass key")
    return held


def unpadded(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip(PADDING)


def signature_of(key: bytes, fields: str) -> str:
    return unpadded(hmac.new(key, fields.encode(), SIGNED_WITH).digest())


def issued_pass(key: bytes, owner: str, item: str, origin: str, now: datetime) -> str:
    ends = math.ceil((now + PASS_LASTS).timestamp() / HOUR_SECONDS) * HOUR_SECONDS
    fields = unpadded(
        PagePass(owner=owner, item=item, origin=origin, ends=ends).model_dump_json().encode()
    )
    return f"{fields}{PARTS_APART}{signature_of(key, fields)}"


def checked_pass(key: bytes, given: str | None, item: str, now: datetime) -> PagePass:
    # The pass an address carries, where it is one that infonium gave, has not ended and opens
    # this item's page; whether its owner holds the item is the library's to say.
    if given is None:
        raise PassRefused(PassRefusal.MISSING)
    shape = PASS_SHAPE.fullmatch(given)
    if shape is None or not hmac.compare_digest(
        shape["signature"], signature_of(key, shape["fields"])
    ):
        raise PassRefused(PassRefusal.FORGED)
    fields = shape["fields"]
    signed = PagePass.model_validate_json(
        base64.urlsafe_b64decode(fields + PADDING * (-len(fields) % 4))
    )
    if signed.ends <= now.timestamp():
        raise PassRefused(PassRefusal.ENDED)
    if signed.item != item:
        raise PassRefused(PassRefusal.ANOTHER_PAGE)
    return signed
