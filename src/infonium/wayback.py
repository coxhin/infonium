import json
import re
from datetime import UTC, datetime
from hashlib import sha256
from ipaddress import ip_address
from typing import BinaryIO
from urllib.parse import urlsplit

import httpx

from infonium.document import HTML_MEDIA_TYPE, PDF_MEDIA_TYPE, Document
from infonium.intake import FETCH_LIMIT_BYTES
from infonium.library import Link, Origin, Subscribed
from infonium.media import is_media_page
from infonium.words import Words

CDX = "https://web.archive.org/cdx/search/cdx"
CDX_FIELDS = ["timestamp", "original", "statuscode", "digest"]
CDX_LIMIT = 20
CDX_BYTES = 64 * 1024
MAX_REPLAYS = 3

LOOKUP_FAILED = Words(
    zh="暂时无法查询 Wayback。原件已保留。请稍后重试或手动输入存档地址。",
    en="Could not search Wayback. The original was kept. Try again later or enter a capture URL.",
)
VERIFY_FAILED = Words(
    zh="暂时无法验证 Wayback 存档。原件已保留。请稍后重试。",
    en="Could not verify the Wayback capture. The original was kept. Try again later.",
)
DIFFERENT = Words(
    zh="存档与本地原件不一致。原件已保留。",
    en="The capture differs from the saved file. The original was kept.",
)


class ArchiveRefused(Exception):
    def __init__(self, reason: Words) -> None:
        super().__init__(reason.en)
        self.reason = reason


class CaptureMiss(ArchiveRefused):
    # A different file or a missing replay leaves other captures worth checking.
    pass


def releasable_source(origin: Origin, document: Document) -> str:
    if not isinstance(origin, (Link, Subscribed)):
        raise ArchiveRefused(Words(zh="来源需要有链接。", en="A linked source is required."))
    audio = document.media_type.startswith("audio/") and not is_media_page(origin.url)
    if document.media_type not in (HTML_MEDIA_TYPE, PDF_MEDIA_TYPE) and not audio:
        raise ArchiveRefused(
            Words(
                zh="只能释放由链接读取的网页、PDF 或音频文件原件。",
                en="Only linked web pages, PDFs and direct audio files can be released.",
            )
        )
    source = urlsplit(origin.url)
    host = source.hostname or ""
    if (
        source.scheme not in ("https", "http")
        or source.username is not None
        or source.password is not None
        or source.query
        or source.fragment
        or "." not in host
        or host.endswith((".local", ".localhost", ".internal"))
        or source.port is not None
    ):
        raise ArchiveRefused(
            Words(
                zh="来源需要不含账号、密码或查询参数的公开网址。",
                en="The source needs a public address without credentials or a query.",
            )
        )
    try:
        address = ip_address(host)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise ArchiveRefused(
                Words(zh="来源需要公开网址。", en="The source needs a public address.")
            )
    return origin.url


def archive_address(source: str, archive: str) -> str:
    prefix = re.fullmatch(r"https://web\.archive\.org/web/([0-9]{14})/(.+)", archive)
    if prefix is None or prefix[2] != source:
        raise ArchiveRefused(
            Words(
                zh="请使用带有完整时间且与来源网址完全一致的 Wayback 存档地址。",
                en="Use a dated Wayback capture of the exact source address.",
            )
        )
    return f"https://web.archive.org/web/{prefix[1]}id_/{source}"


def nearby_captures(client: httpx.Client, source: str, read: datetime) -> list[str]:
    params = {
        "url": source,
        "matchType": "exact",
        "sort": "closest",
        "closest": read.astimezone(UTC).strftime("%Y%m%d%H%M%S"),
        "filter": "statuscode:200",
        "fl": ",".join(CDX_FIELDS),
        "output": "json",
        "limit": str(CDX_LIMIT),
    }
    data = bytearray()
    try:
        with client.stream("GET", CDX, params=params, timeout=10) as reply:
            if reply.status_code != 200:
                raise ArchiveRefused(LOOKUP_FAILED)
            for chunk in reply.iter_bytes(chunk_size=8192):
                if len(data) + len(chunk) > CDX_BYTES:
                    raise ArchiveRefused(LOOKUP_FAILED)
                data.extend(chunk)
        rows = json.loads(data)
    except (httpx.HTTPError, ValueError, RecursionError) as error:
        raise ArchiveRefused(LOOKUP_FAILED) from error
    if not isinstance(rows, list) or (rows and rows[0] != CDX_FIELDS):
        raise ArchiveRefused(LOOKUP_FAILED)

    captures: list[str] = []
    seen: set[str] = set()
    for row in rows[1 : CDX_LIMIT + 1]:
        # Even an exact CDX search groups http with https and sometimes adds www.
        match row:
            case [str(stamp), original, "200", str(digest)] if original == source:
                if not re.fullmatch(r"[0-9]{14}", stamp):
                    continue
                address = f"https://web.archive.org/web/{stamp}/{source}"
                # The index digest only saves repeat downloads. Each candidate still
                # has to match the local file's size and SHA-256 on replay.
                if address in captures or digest in seen:
                    continue
                captures.append(address)
                if digest not in ("", "-"):
                    seen.add(digest)
                if len(captures) == MAX_REPLAYS:
                    break
    return captures


def archive_client(proxy: str | None) -> httpx.Client:
    # Only the index and the raw captures use this connection. Leave HTTPX's usual
    # environment settings in effect when the service names no Wayback proxy.
    return httpx.Client(proxy=proxy, http2=True, timeout=20, follow_redirects=False)


def verified_capture(
    origin: Origin,
    document: Document,
    read: datetime,
    size: int,
    address: str | None,
    *,
    proxy: str | None,
) -> str:
    source = releasable_source(origin, document)
    with archive_client(proxy) as client:
        captures = [address] if address is not None else nearby_captures(client, source, read)
        for capture in captures:
            try:
                raw = archive_address(source, capture)
                verify_capture(client, raw, document.snapshot, size)
            except CaptureMiss:
                if address is not None:
                    raise
                continue
            return capture
    raise ArchiveRefused(
        Words(
            zh="未找到与本地原件完全一致的存档。原件已保留。你也可以手动输入存档地址。",
            en="No matching capture found. The original was kept. You can enter a capture URL.",
        )
    )


def restore_capture(
    origin: Origin, document: Document, address: str, output: BinaryIO, *, proxy: str | None
) -> None:
    raw = archive_address(releasable_source(origin, document), address)
    with archive_client(proxy) as client:
        verify_capture(client, raw, document.snapshot, None, destination=output)


def verify_capture(
    client: httpx.Client,
    raw: str,
    digest: str,
    size: int | None,
    *,
    destination: BinaryIO | None = None,
) -> None:
    # After release only the digest remains. Bound the temporary copy by the
    # same limit as the original download and publish it only after verification.
    limit = FETCH_LIMIT_BYTES if size is None else size
    hashed = sha256()
    received = 0
    try:
        with client.stream("GET", raw) as reply:
            if reply.is_redirect or reply.status_code in (404, 410):
                raise CaptureMiss(
                    Words(zh="Wayback 未返回这份存档。", en="Wayback did not return the capture.")
                )
            if reply.status_code != 200:
                raise ArchiveRefused(VERIFY_FAILED)
            for chunk in reply.iter_bytes(chunk_size=65536):
                received += len(chunk)
                if received > limit:
                    raise CaptureMiss(DIFFERENT)
                hashed.update(chunk)
                if destination is not None:
                    destination.write(chunk)
    except httpx.HTTPError as error:
        raise ArchiveRefused(VERIFY_FAILED) from error
    if (size is not None and received != size) or hashed.hexdigest() != digest:
        raise CaptureMiss(DIFFERENT)
