import re
from hashlib import sha256
from ipaddress import ip_address
from urllib.parse import urlsplit

import httpx

from infonium.document import HTML_MEDIA_TYPE, PDF_MEDIA_TYPE, Document
from infonium.library import Link, Origin, Subscribed
from infonium.media import is_media_page


class ArchiveRefused(Exception):
    pass


def releasable_source(origin: Origin, document: Document) -> str:
    if not isinstance(origin, (Link, Subscribed)):
        raise ArchiveRefused("A linked source is required.")
    audio = document.media_type.startswith("audio/") and not is_media_page(origin.url)
    if document.media_type not in (HTML_MEDIA_TYPE, PDF_MEDIA_TYPE) and not audio:
        raise ArchiveRefused("Only linked web pages, PDFs and direct audio files can be released.")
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
        raise ArchiveRefused("The source needs a public address without credentials or a query.")
    try:
        address = ip_address(host)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise ArchiveRefused("The source needs a public address.")
    return origin.url


def archive_address(origin: Origin, document: Document, archive: str) -> str:
    source = releasable_source(origin, document)
    prefix = re.fullmatch(r"https://web\.archive\.org/web/([0-9]{14})/(.+)", archive)
    if prefix is None or prefix[2] != source:
        raise ArchiveRefused("Use a dated Wayback capture of the exact source address.")
    return f"https://web.archive.org/web/{prefix[1]}id_/{source}"


def verify_capture(raw: str, digest: str, size: int) -> None:
    hashed = sha256()
    received = 0
    try:
        with httpx.stream("GET", raw, timeout=20, follow_redirects=False) as reply:
            if reply.status_code != 200:
                raise ArchiveRefused("Wayback did not return the capture.")
            for chunk in reply.iter_bytes(chunk_size=65536):
                received += len(chunk)
                if received > size:
                    raise ArchiveRefused("The capture differs from the saved file.")
                hashed.update(chunk)
    except httpx.HTTPError as error:
        raise ArchiveRefused("The Wayback capture could not be verified.") from error
    if received != size or hashed.hexdigest() != digest:
        raise ArchiveRefused("The capture differs from the saved file.")
