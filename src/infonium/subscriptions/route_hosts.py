import re
import string
from urllib.parse import parse_qsl, unquote

import ada_url

from infonium import egress
from infonium.subscriptions.feed import SPACE
from infonium.subscriptions.radar import PATH_APART, QUERY

# The hosts a route of RSSHub names for RSSHub to fetch from. An instance given
# ALLOW_USER_SUPPLY_UNSAFE_DOMAIN fetches whatever host such a route names, this machine and its
# networks among them; so the hosts are judged as egress judges an address before RSSHub is asked
# the route, whether the instance was given it or not. A route is read as RSSHub's server reads
# it. Its path is read by the parser of addresses that the server runs on, WHATWG's, which
# Node's is (ada, which infonium runs too): a backslash is a slash there, and dot segments are
# resolved, escaped ones among them. Of its escapes, those of letters, digits and -._~ are read as
# the characters, as every server reads them. What the route holds is then read with every escape
# undone however many times over, since the host of an address may hold one more escape than
# RSSHub undoes; and a host is read as that parser reads one, an IPv4 address in any of the forms
# it takes one in. What RSSHub fetches beyond the route is its own: it looks a host up again,
# follows a redirect, and reads the links of a page it fetched, none of them judged.
USER_APART = "@"
OPENING_BRACKET = "["
CLOSING_BRACKET = "]"
PLUS = "+"
# What the parser is given before a host, and before a path a host that names nothing.
READ_AS_ADDRESS = "http://"
READ_UNDER = "route.invalid"
UNRESERVED = frozenset(string.ascii_letters + string.digits + "-._~")
ESCAPE = re.compile(r"%[0-9A-Fa-f]{2}")
# An address written with its scheme, wherever it stands in a route, as the transform routes,
# /rss, /discuz, /biquge and /wordpress take one. The parser takes any number of slashes or
# backslashes after the scheme, and leaves tabs and line breaks out.
WRITTEN_ADDRESS = re.compile(r"https?:[/\\]*([^/\\?#]*)", re.IGNORECASE)
LEFT_OUT_OF_ADDRESSES = re.compile(r"[\t\n\r]")
# Where the authority of an address ends, at the first of these, and the slashes that a host may
# follow in a part, as one written after the scheme RSSHub gives it, or as an address that keeps
# the scheme of the page it is read on (//host), and that the parser passes over.
AUTHORITY_END = re.compile(r"[/\\?#]")
AUTHORITY_START = "/\\"
# Routes that take a host without its scheme, by the part that holds it: a host, with a user before
# it and a port after it as an address may have them; or an account on a server, user@server, of
# which RSSHub asks the server. Read from RSSHub's routes that ALLOW_USER_SUPPLY_UNSAFE_DOMAIN
# opens to any host. /maccms is among them though the source read holds it to a list of its own
# sites, in case an instance's does not.
HOST_PARTS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"/mastodon/(?:account_id|tag|timeline|remote|trends)/([^/?]+)",
        r"/misskey/notes/featured/([^/?]+)",
        r"/gitlab/explore/[^/?]+/([^/?]+)",
        r"/gitlab/(?:release|tag)/[^/?]+/[^/?]+/([^/?]+)",
        r"/hexo/(?:next|fluid|yilia)/([^/?]+)",
        r"/maccms/([^/?]+)",
    )
)
ACCOUNT_PARTS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"/mastodon/acct/([^/?]+)",
        r"/misskey/users/notes/([^/?]+)",
        r"/fediverse/timeline/([^/?]+)",
        r"/lemmy/([^/?]+)",
    )
)
# Routes that take the domain of their site by their query, with the host RSSHub makes of it.
DOMAIN_QUERIES = (
    (
        re.compile(r"/javbus(?:/|$)", re.IGNORECASE),
        {"domain": "www.{}", "western_domain": "www.{}"},
    ),
    (re.compile(r"/(?:javdb|18comic|91porn)(?:/|$)", re.IGNORECASE), {"domain": "{}"}),
)
# What asks RSSHub for the page of every posting, which it fetches wherever a posting leads.
MODE = "mode"
FULL_TEXT = "fulltext"


def read_through(written: str) -> str:
    # A text as it reads with its escapes undone until none is left, each undoing leaving it
    # shorter, and a plus sign as a space.
    while (read := unquote(written)) != written:
        written = read
    return written.replace(PLUS, SPACE)


def parsed(address: str) -> ada_url.URL | None:
    # An address as the parser reads it; none where it reads no address.
    try:
        return ada_url.URL(address)
    except ValueError:
        return None


def unreserved(escape: re.Match[str]) -> str:
    character = chr(int(escape[0][1:], 16))
    return character if character in UNRESERVED else escape[0]


def routed_path(path: str) -> str:
    # A route's path as RSSHub's server routes it: as the parser reads it, with one slash between
    # its parts, and the escapes that every server reads alike undone. A path the parser cannot
    # read, which no request carries, is read as it is written.
    read = parsed(READ_AS_ADDRESS + READ_UNDER + PATH_APART + path)
    whole = path if read is None else read.pathname
    parts = [ESCAPE.sub(unreserved, part) for part in whole.split(PATH_APART) if part]
    return PATH_APART + PATH_APART.join(parts)


def read_host(written: str) -> str | None:
    # The host that an authority, as a route holds it once it is read through, names as the parser
    # reads it: after any slashes it begins with, up to the first character that ends an
    # authority, after its user and without its port, and an IPv6 address without its brackets.
    # None where the parser reads no host.
    authority = AUTHORITY_END.split(written.lstrip(AUTHORITY_START), maxsplit=1)[0]
    read = parsed(READ_AS_ADDRESS + authority + PATH_APART)
    if read is None:
        return None
    return read.hostname.removeprefix(OPENING_BRACKET).removesuffix(CLOSING_BRACKET)


def judged_parts(path: str) -> set[int]:
    # The parts of a routed path, by their place in it, that hold the host or the account of a
    # route that takes one.
    return {
        found[0].count(PATH_APART)
        for rule in (*HOST_PARTS, *ACCOUNT_PARTS)
        if (found := rule.match(path))
    }


def named_hosts(route: str) -> list[str]:
    # The hosts a route names for RSSHub to fetch from, as the route writes them, read through:
    # those of the addresses it writes with a scheme, those the parts of the routes that take a
    # host or an account hold, and those RSSHub makes of the domain that a route of a site that
    # takes one has in its query.
    path, _, query = route.partition(QUERY)
    routed = routed_path(path)
    read = LEFT_OUT_OF_ADDRESSES.sub("", read_through(routed + QUERY + query))
    written = WRITTEN_ADDRESS.findall(read)
    held = [read_through(found[1]) for rule in HOST_PARTS if (found := rule.match(routed))]
    servers = [
        server
        for rule in ACCOUNT_PARTS
        if (found := rule.match(routed))
        for server in [piece for piece in read_through(found[1]).split(USER_APART) if piece][1:]
    ]
    asked = parse_qsl(query, keep_blank_values=True)
    domains = [
        made.format(read_through(value))
        for rule, made_of in DOMAIN_QUERIES
        if rule.match(routed)
        for name, value in asked
        if (made := made_of.get(name)) is not None
    ]
    return [host for host in [*written, *held, *servers, *domains] if host]


def hosts_written_out(route: str) -> list[str]:
    # The hosts the parts of a route would name where RSSHub writes a part where an address's host
    # goes, as many routes write the name of a site's own part (https://<part>.example.com): a
    # part that holds a /, ?, # or \, which only an escape puts in a part, ends the host there,
    # before the site's own domain, so the part names the host before it, read as the parser reads
    # it. An @ alone does not: the site's domain still follows it. A part that named_hosts judges,
    # and one that is an address written with its scheme, are not read again.
    routed = routed_path(route.partition(QUERY)[0])
    judged = judged_parts(routed)
    parts = [
        LEFT_OUT_OF_ADDRESSES.sub("", read_through(part)).lstrip(AUTHORITY_START)
        for part in routed.split(PATH_APART)
    ]
    return [
        host
        for place, part in enumerate(parts)
        if place not in judged
        and AUTHORITY_END.search(part)
        and not WRITTEN_ADDRESS.match(part)
        and (host := read_host(part)) is not None
    ]


def refused_name(written: str) -> str | None:
    # A host a route names, where it is refused: one the parser reads no host of, as written; and
    # one that names nothing here, which may name another host in RSSHub's container, or has an
    # address that is not public, as the parser reads it.
    host = read_host(written)
    if host is None:
        return written
    found = egress.looked_up(host)
    return host if not found or egress.not_public(found) else None


def refused_host(route: str) -> str | None:
    # The first host that a route names for RSSHub to fetch from and that is not public. A host
    # the route names is public where it has addresses here, all of them public. A host a part
    # names only where RSSHub writes it as one is refused where it has an address here that is
    # not public, as the part is most likely no host at all.
    named = [
        refused for written in named_hosts(route) if (refused := refused_name(written)) is not None
    ]
    written_out = [
        host for host in hosts_written_out(route) if egress.not_public(egress.looked_up(host))
    ]
    return next(iter([*named, *written_out]), None)


def asks_full_text(route: str) -> bool:
    asked = parse_qsl(route.partition(QUERY)[2], keep_blank_values=True)
    return any(
        name == MODE and read_through(value).casefold() == FULL_TEXT for name, value in asked
    )
