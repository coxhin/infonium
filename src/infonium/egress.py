import re
import select
import socket
import ssl
import struct
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager, suppress
from enum import IntEnum, StrEnum
from ipaddress import (
    IPv4Address,
    IPv4Network,
    IPv6Address,
    IPv6Network,
    ip_address,
    ip_network,
)
from pathlib import Path
from queue import SimpleQueue
from socketserver import BaseRequestHandler, ThreadingTCPServer
from threading import BoundedSemaphore, Lock, Thread, local
from typing import Any

import httpcore
import httpx
import psutil
from pydantic import BaseModel

from infonium import lineage
from infonium.document import error_text

type Address = IPv4Address | IPv6Address
type Network = IPv4Network | IPv6Network

# Networks of the special-purpose registries that Python counts as global, and that reach no
# host of the internet: the 6to4 relays' anycast, IPv4 translated by SIIT, the old site-local
# addresses, the segment routing SIDs and the dummy prefix for discarding.
NOT_PUBLIC_NETWORKS: tuple[Network, ...] = (
    IPv4Network("192.88.99.0/24"),
    IPv6Network("::ffff:0:0:0/96"),
    IPv6Network("fec0::/10"),
    IPv6Network("5f00::/16"),
    IPv6Network("100:0:0:1::/64"),
)
# IPv6 prefixes whose last 32 bits are an IPv4 address that a host or a gateway connects to:
# the IPv4-compatible form and the prefix of translation by NAT64.
IPV4_CARRYING_PREFIXES = (IPv6Network("::/96"), IPv6Network("64:ff9b::/96"))
IPV4_PART = 0xFFFF_FFFF
# An interface names its IPv6 addresses with the zone they belong to after this mark.
ZONE_MARK = "%"

LOOPBACK = "127.0.0.1"
EVERY_PORT = 0
# Where Linux lists the TCP sockets of this machine over IPv4, which the proxy is reached by:
# each line holds a socket's own address and its peer's side by side, an address written as
# the machine holds it in a word, then its port, and the socket's number among the inodes.
TCP_TABLE = "/proc/net/tcp"
TABLE_INODE = 9
MACHINE_WORD = "=I"
# The proxy speaks SOCKS 5, which carries every connection a browser opens, a WebSocket and a
# secure connection alike, as a plain connection to a named host and port, and through which
# Chrome sends the name of a host unresolved. No library proxy embeds in the renderer's own
# process: proxy.py, whose hook judges the resolved address, serves its connections in a
# process of its own, so that what it refused never reaches the renderer, and connects to
# the name itself when the hook gives no address.
SOCKS_VERSION = 5
# How a browser is told that a proxy speaks it, before the proxy's host and port.
PROXY_SCHEME = f"socks{SOCKS_VERSION}"
NO_AUTHENTICATION = 0
CONNECT = 1
RESERVED = 0
GREETING_BYTES = 2
REQUEST_HEADER_BYTES = 4
NAME_LENGTH_BYTES = 1
PORT_BYTES = 2
IPV4_BYTES = 4
IPV6_BYTES = 16
# A host as Chrome names it: a name of letters, digits, dots, hyphens and the underscores
# some names carry, or an IPv6 address, which it sends as a name too, in brackets or bare.
HOST_NAME = re.compile(r"\[?(?P<host>[A-Za-z0-9._:-]+)\]?")
# How long the browser is given for the whole handshake in which it says where it wants to
# go, and a host to take a connection at any of its addresses; how many connections the proxy
# carries at once, which is more than Chrome opens through one proxy (32); and how much of a
# connection is passed on at a time.
HANDSHAKE_LIMIT_SECONDS = 10.0
CONNECTION_LIMIT_SECONDS = 15.0
# How long a host is given to close its side of a connection once the browser has closed its
# own: one that holds it open longer is cut off, so that it holds none of the connections the
# proxy carries at once.
CLOSING_LIMIT_SECONDS = 5.0
CONNECTIONS_AT_ONCE = 64
RELAYED_BYTES = 64 * 1024

# What a wait on a connection of the public transport says that would end at once, its
# thread's time being up.
TIME_UP = "the time of the fetch is up"
# The failures of httpcore by the kinds of httpx that the callers of a client catch: httpx's
# own transport raises those, and takes no network backend through which the judgment would
# make its connections.
HTTPX_FAILURES: dict[type[Exception], type[httpx.TransportError]] = {
    httpcore.ConnectTimeout: httpx.ConnectTimeout,
    httpcore.ReadTimeout: httpx.ReadTimeout,
    httpcore.WriteTimeout: httpx.WriteTimeout,
    httpcore.PoolTimeout: httpx.PoolTimeout,
    httpcore.TimeoutException: httpx.TimeoutException,
    httpcore.ConnectError: httpx.ConnectError,
    httpcore.ReadError: httpx.ReadError,
    httpcore.WriteError: httpx.WriteError,
    httpcore.NetworkError: httpx.NetworkError,
    httpcore.ProxyError: httpx.ProxyError,
    httpcore.UnsupportedProtocol: httpx.UnsupportedProtocol,
    httpcore.LocalProtocolError: httpx.LocalProtocolError,
    httpcore.RemoteProtocolError: httpx.RemoteProtocolError,
    httpcore.ProtocolError: httpx.ProtocolError,
}

# The moment, on the monotonic clock, by which every wait on a connection that a thread makes
# through the public transport ends, where the thread set one; and where the thread keeps the
# connections it makes, where it keeps them.
waits_end = local()


class Connections:
    # The connections a thread made through the public transport, kept so that another thread
    # can end every wait on them at once, as a look given up does: each is shut for reading and
    # writing, which wakes a read that waits on it, and left for its own thread to close. One
    # made once they were shut is shut as it is made.
    def __init__(self) -> None:
        self.lock = Lock()
        self.made: list[socket.socket] = []
        self.shut = False

    def keep(self, connection: socket.socket) -> None:
        with self.lock:
            self.made.append(connection)
            if self.shut:
                shut(connection)

    def shut_every_one(self) -> None:
        with self.lock:
            self.shut = True
            for connection in self.made:
                shut(connection)


def shut(connection: socket.socket) -> None:
    # A secure connection is shut by its socket's own operation, which leaves the secure layer
    # as it is for its thread to find the connection ended; one closed already is passed over.
    with suppress(OSError):
        socket.socket.shutdown(connection, socket.SHUT_RDWR)


class AddressKind(IntEnum):
    IPV4 = 1
    NAME = 3
    IPV6 = 4


class SocksReply(IntEnum):
    SUCCEEDED = 0
    GENERAL_FAILURE = 1
    NOT_ALLOWED = 2
    COMMAND_NOT_SUPPORTED = 7
    ADDRESS_KIND_NOT_SUPPORTED = 8


class RefusalKind(StrEnum):
    # Why the proxy did not make a connection: the host has an address that is not public, or
    # the connection failed.
    NOT_PUBLIC = "not-public"
    FAILED = "failed"


class Refusal(BaseModel):
    # A connection a program asked the proxy for and did not get, and why.
    host: str
    port: int
    kind: RefusalKind
    reason: str


class NotPublicAddress(Exception):
    # A host that no connection is made to, as it has an address that is not public. What it
    # says names the address, which no reader is told: whoever tells a reader of the refusal
    # names the address the reader gave instead.
    pass


class MalformedRequest(Exception):
    # A request that is not SOCKS 5 as a browser speaks it, and the reply that says so.
    def __init__(self, reply: SocksReply) -> None:
        super().__init__(reply.name)
        self.reply = reply


def carried_addresses(address: Address) -> list[IPv4Address]:
    # The IPv4 addresses an IPv6 address carries inside it, which a host or a gateway on the
    # way connects to in its place.
    if isinstance(address, IPv4Address):
        return []
    return [
        *[inner for inner in (address.ipv4_mapped, address.sixtofour) if inner is not None],
        *(address.teredo or ()),
        *[
            IPv4Address(int(address) & IPV4_PART)
            for prefix in IPV4_CARRYING_PREFIXES
            if address in prefix
        ],
    ]


def is_public(address: Address, own_networks: Sequence[Network]) -> bool:
    # An address is public when it, and every IPv4 address it carries, is reachable across
    # the internet, names one host, and lies in no network that this machine stands in.
    refused = (*NOT_PUBLIC_NETWORKS, *own_networks)
    return all(
        each.is_global
        and not each.is_multicast
        and not any(each.version == network.version and each in network for network in refused)
        for each in (address, *carried_addresses(address))
    )


def network_of(address: str, netmask: str | None) -> Network:
    # The network an interface's address stands in, by its address and its mask; an address
    # given without a mask stands for itself alone.
    host = ip_address(address.split(ZONE_MARK)[0])
    length = host.max_prefixlen if netmask is None else bin(int(ip_address(netmask))).count("1")
    return ip_network((host, length), strict=False)


def table_address(host: str, port: int) -> str:
    return f"{struct.unpack(MACHINE_WORD, socket.inet_aton(host))[0]:08X}:{port:04X}"


def connection_sockets(own: tuple[str, int], peer: tuple[str, int]) -> set[int]:
    # The socket that holds one end of a TCP connection over IPv4, by its number, where the
    # connection is still there.
    pair = f"{table_address(*own)} {table_address(*peer)}"
    return {
        int(line.split()[TABLE_INODE])
        for line in Path(TCP_TABLE).read_text().splitlines()
        if pair in line
    }


def own_networks() -> list[Network]:
    # The networks this machine stands in, as its interfaces hold them now: each address of
    # its own with its prefix, and the far end of an interface that leads to one host.
    return [
        network
        for addresses in psutil.net_if_addrs().values()
        for entry in addresses
        if entry.family in (socket.AF_INET, socket.AF_INET6)
        for network in (
            network_of(entry.address, entry.netmask),
            *([network_of(entry.ptp, None)] if entry.ptp else []),
        )
    ]


def not_public(found: list[tuple[Any, ...]]) -> list[str]:
    # Of the addresses a lookup found, those that are not public, judged against the networks
    # of this machine as they stand, since they change.
    networks = own_networks()
    return [place[0] for *_, place in found if not is_public(ip_address(place[0]), networks)]


def looked_up(host: str) -> list[tuple[Any, ...]]:
    # The addresses of every family that a lookup finds for a host another program connects to:
    # none for a name that names nothing, or that no lookup takes.
    try:
        return socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (socket.gaierror, ValueError):
        return []


def public_connection(host: str, port: int, limit: float) -> socket.socket:
    # A connection to a host, made to an address that was judged, within the time given: the
    # name is looked up once. The addresses are tried in the order the lookup gives them, each
    # with an equal share of the time left, as a browser goes on to the next address of a host
    # it cannot reach at one. What is written is sent at once, as httpcore's own connections do.
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_ADDRCONFIG)
    refused = not_public(found)
    if refused:
        raise NotPublicAddress(f"{refused[0]} is not a public address")
    deadline = time.monotonic() + limit
    failures: list[OSError] = []
    for tried, (family, kind, protocol, _, place) in enumerate(found):
        connection = socket.socket(family, kind, protocol)
        connection.settimeout((deadline - time.monotonic()) / (len(found) - tried))
        try:
            connection.connect(place)
        except OSError as failure:
            connection.close()
            failures.append(failure)
            continue
        connection.settimeout(None)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return connection
    raise failures[-1]


@contextmanager
def waits_ending_by(moment: float) -> Iterator[None]:
    # While it lasts, every wait on a connection that this thread makes through the public
    # transport ends by the moment given on the monotonic clock.
    waits_end.at = moment
    try:
        yield
    finally:
        del waits_end.at


@contextmanager
def connections_kept_in(kept: Connections) -> Iterator[None]:
    # While it lasts, every connection this thread makes through the public transport is kept
    # in the connections given.
    waits_end.kept = kept
    try:
        yield
    finally:
        del waits_end.kept


def within(timeout: float | None) -> float | None:
    # A wait on a connection, cut to end when its thread's time is up, where the thread set a
    # moment for it; one that would end at once has timed out.
    ends: float | None = getattr(waits_end, "at", None)
    if ends is None:
        return timeout
    left = ends - time.monotonic()
    if left <= 0:
        raise TimeoutError(TIME_UP)
    return left if timeout is None else min(timeout, left)


def is_readable(connection: socket.socket) -> bool:
    # Whether a read would end at once, which for a connection that waits for its next request
    # is its server having closed it.
    if connection.fileno() < 0:
        return True
    poll = select.poll()
    poll.register(connection, select.POLLIN)
    return bool(poll.poll(0))


@contextmanager
def failing_as(overdue: type[Exception], broken: type[Exception]) -> Iterator[None]:
    # A failure of a connection, as httpcore names it for the step that failed.
    try:
        yield
    except TimeoutError as failure:
        raise overdue(error_text(failure)) from failure
    except OSError as failure:
        raise broken(error_text(failure)) from failure


@contextmanager
def failing_as_httpx() -> Iterator[None]:
    # A failure of httpcore's, as httpx's own transport names it.
    try:
        yield
    except tuple(HTTPX_FAILURES) as failure:
        named = next(kind for kind in type(failure).__mro__ if kind in HTTPX_FAILURES)
        raise HTTPX_FAILURES[named](error_text(failure)) from failure


class JudgedStream(httpcore.NetworkStream):
    # A connection that egress's judgment made, or the secure connection made over it, as
    # httpcore's own streams speak over a socket.
    def __init__(self, connection: socket.socket) -> None:
        self.connection = connection
        kept: Connections | None = getattr(waits_end, "kept", None)
        if kept is not None:
            kept.keep(connection)

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        with failing_as(httpcore.ReadTimeout, httpcore.ReadError):
            self.connection.settimeout(within(timeout))
            return self.connection.recv(max_bytes)

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        with failing_as(httpcore.WriteTimeout, httpcore.WriteError):
            self.connection.settimeout(within(timeout))
            self.connection.sendall(buffer)

    def close(self) -> None:
        self.connection.close()

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.NetworkStream:
        # The certificate is checked for the host the address names, whatever address of it
        # the connection was made to.
        try:
            with failing_as(httpcore.ConnectTimeout, httpcore.ConnectError):
                self.connection.settimeout(within(timeout))
                secured = ssl_context.wrap_socket(self.connection, server_hostname=server_hostname)
        except BaseException:
            self.connection.close()
            raise
        return JudgedStream(secured)

    def get_extra_info(self, info: str) -> Any:
        # httpcore asks of a secure connection the protocol agreed on, which the socket tells.
        match info:
            case "ssl_object" if isinstance(self.connection, ssl.SSLSocket):
                return self.connection
            case "socket":
                return self.connection
            case "client_addr":
                return self.connection.getsockname()
            case "server_addr":
                return self.connection.getpeername()
            case "is_readable":
                return is_readable(self.connection)
            case _:
                return None


class PublicBackend(httpcore.NetworkBackend):
    # Every connection is made by egress's judgment, as the browser's are: the host's name is
    # looked up once, every address it has must be public, and the connection is made to an
    # address that was judged, in the time that judgment allows. A redirect to another host
    # is a connection of its own, and judged as one.
    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.NetworkStream:
        with failing_as(httpcore.ConnectTimeout, httpcore.ConnectError):
            # No connection is begun once its thread's time is up; the making of one is given
            # the time the caller gives it, as far as the thread's time allows, and otherwise
            # the time the judgment gives it.
            limit = within(timeout)
            connected = public_connection(
                host, port, CONNECTION_LIMIT_SECONDS if limit is None else limit
            )
            return JudgedStream(connected)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class AnswerBytes(httpx.SyncByteStream):
    # The body of an answer that httpcore read, for httpx.
    def __init__(self, answer: httpcore.Response) -> None:
        self.answer = answer

    def __iter__(self) -> Iterator[bytes]:
        with failing_as_httpx():
            yield from self.answer.iter_stream()

    def close(self) -> None:
        self.answer.close()


class PublicTransport(httpx.BaseTransport):
    # httpx's requests sent over a pool of httpcore's connections, each made through
    # PublicBackend. A secure connection's certificate is checked by httpx's own context: it
    # must name the host, and an authority must have signed it that certifi lists, or the file
    # SSL_CERT_FILE names. A host refused by the judgment is raised as NotPublicAddress.
    def __init__(self) -> None:
        self.pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(), network_backend=PublicBackend()
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        with failing_as_httpx():
            answer = self.pool.handle_request(
                httpcore.Request(
                    method=request.method,
                    url=httpcore.URL(
                        scheme=request.url.raw_scheme,
                        host=request.url.raw_host,
                        port=request.url.port,
                        target=request.url.raw_path,
                    ),
                    headers=request.headers.raw,
                    content=request.stream,
                    extensions=request.extensions,
                )
            )
        return httpx.Response(
            status_code=answer.status,
            headers=answer.headers,
            stream=AnswerBytes(answer),
            extensions=answer.extensions,
        )

    def close(self) -> None:
        self.pool.close()


def public_transport() -> httpx.BaseTransport:
    # What every address that a reader gave, or that a source led to, is fetched through.
    return PublicTransport()


def socks_reply(reply: SocksReply) -> bytes:
    # A reply of SOCKS 5, which carries an address no browser reads: a zero IPv4 address
    # and port.
    return bytes(
        [SOCKS_VERSION, reply, RESERVED, AddressKind.IPV4, *bytes(IPV4_BYTES), *bytes(PORT_BYTES)]
    )


def received(connection: socket.socket, size: int, deadline: float) -> bytes:
    # The next bytes the browser sends, as many as asked for, by the moment on the monotonic
    # clock that the handshake ends at. A socket with a time limit hands back what has come
    # so far, however much is asked for, so what is missing is read again.
    content = b""
    while len(content) < size:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"the browser said only {content!r} in the time of a handshake")
        connection.settimeout(left)
        part = connection.recv(size - len(content))
        if not part:
            raise ConnectionError(
                f"the browser closed the connection to the proxy after {content!r}"
            )
        content += part
    return content


def asked_destination(client: socket.socket) -> tuple[str, int]:
    # The host and port a browser asks the proxy to connect it to, within the time of a
    # handshake.
    deadline = time.monotonic() + HANDSHAKE_LIMIT_SECONDS
    _, method_count = received(client, GREETING_BYTES, deadline)
    received(client, method_count, deadline)
    client.sendall(bytes([SOCKS_VERSION, NO_AUTHENTICATION]))
    version, command, _, kind = received(client, REQUEST_HEADER_BYTES, deadline)
    if version != SOCKS_VERSION:
        raise MalformedRequest(SocksReply.GENERAL_FAILURE)
    if command != CONNECT:
        raise MalformedRequest(SocksReply.COMMAND_NOT_SUPPORTED)
    match kind:
        case AddressKind.IPV4:
            host = str(IPv4Address(received(client, IPV4_BYTES, deadline)))
        case AddressKind.IPV6:
            host = str(IPv6Address(received(client, IPV6_BYTES, deadline)))
        case AddressKind.NAME:
            name_length = received(client, NAME_LENGTH_BYTES, deadline)[0]
            name = HOST_NAME.fullmatch(received(client, name_length, deadline).decode("latin-1"))
            if name is None:
                raise MalformedRequest(SocksReply.GENERAL_FAILURE)
            host = name["host"]
        case _:
            raise MalformedRequest(SocksReply.ADDRESS_KIND_NOT_SUPPORTED)
    return host, int.from_bytes(received(client, PORT_BYTES, deadline))


def relayed(source: socket.socket, sink: socket.socket) -> None:
    # Passes on what one side sends until it closes; a side that breaks the connection off
    # ends the relay as one that closed.
    with suppress(OSError):
        while chunk := source.recv(RELAYED_BYTES):
            sink.sendall(chunk)
        sink.shutdown(socket.SHUT_WR)


class PublicProxy(ThreadingTCPServer):
    # The proxy a program of infonium's connects through: a browser, or yt-dlp. It serves only
    # the processes it is given, as they stand when a connection comes, which infonium started;
    # it connects only to public addresses, and hands what it refused to the one who reads
    # them, through a queue that each connection only writes to.
    daemon_threads = True
    # Connections wait to be looked at, as many as are carried at once, rather than be turned
    # away while others are.
    request_queue_size = CONNECTIONS_AT_ONCE

    def __init__(self, served: Callable[[], list[psutil.Process]]) -> None:
        super().__init__((LOOPBACK, EVERY_PORT), SocksConnection)
        self.served = served
        self.refused: SimpleQueue[Refusal] = SimpleQueue()
        self.carried = BoundedSemaphore(CONNECTIONS_AT_ONCE)
        self.holders: list[psutil.Process] = []

    def port(self) -> int:
        return int(self.server_address[1])

    def refuse(self, refusal: Refusal) -> None:
        self.refused.put(refusal)

    def refusals(self) -> list[Refusal]:
        # What the proxy refused since it was last asked.
        found: list[Refusal] = []
        while not self.refused.empty():
            found.append(self.refused.get())
        return found

    def verify_request(self, request: Any, client_address: Any) -> bool:
        # A connection is taken, before it holds any of the connections carried at once, only
        # when the process that holds its other end is the one that held those before, as the
        # browser's process for the network, or, while none is known or it has ended, one of
        # the processes the proxy serves. Another process of this machine, of any user, finds
        # the proxy closed, and a look at one process is all its connection costs.
        sockets = connection_sockets(client_address, (LOOPBACK, self.port()))
        holders = [holder for holder in self.holders if lineage.is_alive(holder)]
        for process in holders or self.served():
            if sockets & lineage.held_sockets(lineage.held_descriptors([process])):
                self.holders = [process]
                return True
        return False

    def process_request(self, request: Any, client_address: Any) -> None:
        # A connection beyond those the proxy carries at once is closed as it comes.
        if self.carried.acquire(blocking=False):
            super().process_request(request, client_address)
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.carried.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        # A connection the browser breaks off, or holds silent past its time, ends there; the
        # browser opens connections ahead of its needs and drops those it does not use.
        if not isinstance(sys.exception(), OSError):
            super().handle_error(request, client_address)


class SocksConnection(BaseRequestHandler):
    # One connection a program asks the proxy for, carried until either side closes it.
    server: PublicProxy

    def handle(self) -> None:
        client: socket.socket = self.request
        try:
            host, port = asked_destination(client)
        except MalformedRequest as malformed:
            client.sendall(socks_reply(malformed.reply))
            return
        # The program is told only that the connection was refused; the proxy keeps the
        # reason, for the report of a page that could not be opened.
        try:
            upstream = public_connection(host, port, CONNECTION_LIMIT_SECONDS)
        except (OSError, NotPublicAddress) as refused:
            kind = (
                RefusalKind.NOT_PUBLIC
                if isinstance(refused, NotPublicAddress)
                else RefusalKind.FAILED
            )
            self.server.refuse(Refusal(host=host, port=port, kind=kind, reason=error_text(refused)))
            client.sendall(socks_reply(SocksReply.NOT_ALLOWED))
            return
        with upstream:
            client.settimeout(None)
            client.sendall(socks_reply(SocksReply.SUCCEEDED))
            answers = Thread(target=relayed, args=(upstream, client), daemon=True)
            answers.start()
            relayed(client, upstream)
            answers.join(CLOSING_LIMIT_SECONDS)
            with suppress(OSError):
                upstream.shutdown(socket.SHUT_RDWR)
            answers.join()
