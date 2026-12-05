import re
import string
from urllib.parse import parse_qsl, unquote

import ada_url

from infonium import egress
from infonium.subscriptions.feed import SPACE
from infonium.subscriptions.radar import PATH_APART, QUERY, QUERY_APART, VALUE_GIVEN

# The hosts a route of RSSHub names for RSSHub to fetch from. An instance given
# ALLOW_USER_SUPPLY_UNSAFE_DOMAIN fetches whatever host such a route names, this machine and its
# networks among them; so the hosts are judged as egress judges an address before RSSHub is asked
# the route, whether the instance was given it or not. A route is read as RSSHub's server reads
# it. Its path is read by the parser of addresses that the server runs on, WHATWG's, which
# Node's is (ada, which infonium runs too): a backslash is a slash there, and dot segments are
# resolved, escaped ones among them. Of its escapes, those of letters, digits and -._~ are read as
# the characters, as every server reads them. What the route holds is then read as RSSHub's
# server gives it to a route, its escapes undone once, as a route that undoes them again reads
# it, however many times over, and with every escape undone: an escape that the server leaves,
# as of a # or a /, ends no host in the address RSSHub makes, so that an @ after it begins the
# host. A host is read from each reading as that parser reads one, an IPv4 address in any of the
# forms it takes one in, and every host so read is judged. What RSSHub fetches beyond the route
# is its own: it looks a host up again, follows a redirect, and reads the links of a page it
# fetched, none of them judged.
USER_APART = "@"
OPENING_BRACKET = "["
CLOSING_BRACKET = "]"
PLUS = "+"
# RSSHub's server, Hono, undoes the escapes of a route's part, and of a value of its query, a run
# of them at a time: a run that reads as UTF-8 becomes the characters it reads as, and one that
# does not stays as it is, an escaped # or @ in it among them. In a value of a query, a plus sign
# is a space first.
ESCAPE_RUN = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
ESCAPE_MARK = "%"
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
# Of those, the routes that take the user written with an @ before it, as @user@server: Mastodon
# passes over every @ an account begins with, and Misskey over one. RSSHub takes the server of an
# account as one of the pieces after its first @, which one by the route: lemmy the one after
# the only @, the fediverse the one after the first, Mastodon the second piece of those that are
# not empty, and Misskey the one after the user.
MARKED_USERS = re.compile(r"/(?:mastodon/acct|misskey/users/notes)/", re.IGNORECASE)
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


def undone_once(written: str) -> str:
    # A text with its escapes undone once, as RSSHub's server undoes them.
    def undone(run: re.Match[str]) -> str:
        try:
            return bytes.fromhex(run[0].replace(ESCAPE_MARK, "")).decode()
        except UnicodeDecodeError:
            return run[0]

    return ESCAPE_RUN.sub(undone, written)


def readings(written: str) -> list[str]:
    # The ways a part of a route, or a value of its query, may be read where RSSHub makes an
    # address of it: as RSSHub's server gives it to a route, again and again as a route that
    # undoes its escapes itself reads it, each undoing leaving it shorter, and read through.
    read = [undone_once(written)]
    while (again := undone_once(read[-1])) != read[-1]:
        read.append(again)
    return list(dict.fromkeys([*read, read_through(written)]))


def asked_values(query: str) -> list[tuple[str, str]]:
    # The names of a query, read as a server reads them, each with its value as it is written,
    # with a plus sign as a space.
    asked = [piece.partition(VALUE_GIVEN) for piece in query.split(QUERY_APART)]
    return [
        (unquote(name.replace(PLUS, SPACE)), value.replace(PLUS, SPACE)) for name, _, value in asked
    ]


def account_servers(account: str, user_marked: bool) -> list[str]:
    # The servers one reading of an account names: every piece after its first @, empty ones
    # aside, as RSSHub takes one of them for the server and which one depends on the route. An
    # @ that a route takes before the user begins no server.
    named = account.lstrip(USER_APART) if user_marked else account
    return [piece for piece in named.split(USER_APART)[1:] if piece]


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
    # The hosts a route names for RSSHub to fetch from, as each reading of the route writes them,
    # each once: those of the addresses it writes with a scheme, those the parts of the routes
    # that take a host or an account hold, and those RSSHub makes of the domain that a route of a
    # site that takes one has in its query.
    path, _, query = route.partition(QUERY)
    routed = routed_path(path)
    written = [
        host
        for reading in readings(routed + QUERY + query)
        for host in WRITTEN_ADDRESS.findall(LEFT_OUT_OF_ADDRESSES.sub("", reading))
    ]
    held = [
        reading
        for rule in HOST_PARTS
        if (found := rule.match(routed))
        for reading in readings(found[1])
    ]
    user_marked = MARKED_USERS.match(routed) is not None
    servers = [
        server
        for rule in ACCOUNT_PARTS
        if (found := rule.match(routed))
        for reading in readings(found[1])
        for server in account_servers(reading, user_marked)
    ]
    domains = [
        made.format(reading)
        for rule, made_of in DOMAIN_QUERIES
        if rule.match(routed)
        for name, value in asked_values(query)
        if (made := made_of.get(name)) is not None
        for reading in readings(value)
    ]
    return list(dict.fromkeys(host for host in [*written, *held, *servers, *domains] if host))


def written_out_host(reading: str) -> str | None:
    # The host a reading of a part names where RSSHub writes the part where an address's host
    # goes: where it holds a /, ?, # or \, which ends the host there, before the site's own
    # domain, the host before it, read as the parser reads it; none where it holds none of them,
    # or is an address written with its scheme.
    read = LEFT_OUT_OF_ADDRESSES.sub("", reading).lstrip(AUTHORITY_START)
    if not AUTHORITY_END.search(read) or WRITTEN_ADDRESS.match(read):
        return None
    return read_host(read)


def hosts_written_out(route: str) -> list[str]:
    # The hosts the parts of a route would name where RSSHub writes a part where an address's host
    # goes, as many routes write the name of a site's own part (https://<part>.example.com), as
    # each reading of the part names one, each once. Only an escape puts a /, ?, # or \ in a part.
    # An @ alone names no host there: the site's domain still follows it. A part that
    # named_hosts judges is not read again.
    routed = routed_path(route.partition(QUERY)[0])
    judged = judged_parts(routed)
    return list(
        dict.fromkeys(
            host
            for place, part in enumerate(routed.split(PATH_APART))
            if place not in judged
            for reading in readings(part)
            if (host := written_out_host(reading)) is not None
        )
    )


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
