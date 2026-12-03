import asyncio
import socket
from collections.abc import Callable, Mapping
from ipaddress import ip_address
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from starlette.types import Receive, Scope, Send

# Sites that a test fetches from through egress's judgment. They are served by a server of this
# machine, which the real judgment refuses, so a stand-in for the judgment takes the names of
# the test's sites for public and leads them to that server; every other host is judged as
# egress judges it. The default run refuses to look up any name, so names are looked up as a
# resolver of this machine would, without the network: an address stands for itself, and a
# name for the addresses the site gives it, localhost for this machine among them.
PUBLIC_LOOKING = frozenset({"pictures.test", "news.test", "cdn.test"})
LOCALHOST = ("127.0.0.1", "::1")
LOCAL_NAMES = {"localhost": LOCALHOST}
# A name that a resolver gives an address of a home network for, beside a public one.
REBOUND_NAME = "rebound.example"
REBOUND_ADDRESSES = ("93.184.215.14", "192.168.1.20")
HTTPS_PORT = 443


class Answer(BaseModel):
    # How the site answers a path: a status, headers, and a body sent in as many pieces as
    # given, after a wait before the head and a pause after each piece. A body is sent with its
    # length unless it is chunked, or claimed to be of another length.
    status: int = 200
    headers: dict[str, str] = {}
    body: bytes = b""
    pieces: int = 1
    wait: float = 0
    pause: float = 0
    chunked: bool = False
    claimed: int | None = None


def moved(address: str) -> Answer:
    return Answer(status=302, headers={"location": address})


def resolver(names: Mapping[str, tuple[str, ...]]) -> Callable[..., list[Any]]:
    # A lookup as a resolver of this machine answers it, without the network: an address stands
    # for itself, a name for the addresses named for it, and any other name names nothing.
    def lookup(host: str, port: Any, *arguments: Any, **options: Any) -> list[Any]:
        addresses = names.get(host, (host,))
        try:
            found = [ip_address(address) for address in addresses]
        except ValueError:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known") from None
        return [
            (
                socket.AF_INET6 if address.version == 6 else socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                (str(address), port, 0, 0) if address.version == 6 else (str(address), port),
            )
            for address in found
        ]

    return lookup


class PublicSite:
    # The site of this machine, answering in the order it is asked: what it heard, by host and
    # path, and the most requests it answered at once. The names it answers for are taken for
    # public, and a test may add others; a host may be led to a server of a socket of its own
    # instead; and the resolver gives a name the addresses named for it.
    def __init__(self) -> None:
        self.answers: dict[str, Answer] = {}
        self.heard: list[tuple[str, dict[str, str]]] = []
        self.answering = 0
        self.most_at_once = 0
        self.public_names = set(PUBLIC_LOOKING)
        self.servers: dict[str, Path] = {}
        self.names: dict[str, tuple[str, ...]] = {
            **LOCAL_NAMES,
            REBOUND_NAME: REBOUND_ADDRESSES,
        }
        # Where the site answers over TLS, while it does.
        self.secure: Path | None = None

    def reset(self) -> None:
        self.answers.clear()
        self.heard.clear()
        self.most_at_once = 0

    def asked(self) -> list[str]:
        # What was asked for, in no order: pictures are asked for several at a time.
        return sorted(address for address, _ in self.heard)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        headers = {
            name.decode("latin-1"): value.decode("latin-1") for name, value in scope["headers"]
        }
        self.heard.append((f"{headers['host']}{scope['path']}", headers))
        self.answering += 1
        self.most_at_once = max(self.most_at_once, self.answering)
        try:
            answer = self.answers.get(scope["path"], Answer(status=404))
            await asyncio.sleep(answer.wait)
            head = [(name.encode(), value.encode()) for name, value in answer.headers.items()]
            if not answer.chunked:
                length = len(answer.body) if answer.claimed is None else answer.claimed
                head.append((b"content-length", str(length).encode()))
            await send({"type": "http.response.start", "status": answer.status, "headers": head})
            size = max(1, -(-len(answer.body) // answer.pieces))
            for start in range(0, len(answer.body), size):
                piece = answer.body[start : start + size]
                await send({"type": "http.response.body", "body": piece, "more_body": True})
                await asyncio.sleep(answer.pause)
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        finally:
            self.answering -= 1
