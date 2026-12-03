import re
from urllib.parse import parse_qsl

from infonium import egress
from infonium.subscriptions.fetcher import read_through

# The hosts a route of RSSHub names for RSSHub to fetch from. The local RSSHub runs with
# ALLOW_USER_SUPPLY_UNSAFE_DOMAIN, under which it fetches whatever host such a route names, this
# machine and its networks among them; so the hosts are judged as egress judges an address before
# RSSHub is asked the route. A route is read as RSSHub reads it, and then with every escape undone
# however many times over, since the host of an address may hold one more escape than RSSHub
# undoes. What RSSHub fetches beyond the route is its own: it looks a host up again, follows a
# redirect, and reads the links of a page it fetched, none of them judged.
QUERY_START = "?"
PART_APART = "/"
USER_APART = "@"
PORT_APART = ":"
OPENING_BRACKET = "["
CLOSING_BRACKET = "]"
# An address written with its scheme, wherever it stands in a route, as the transform routes,
# /rss, /discuz, /biquge and /wordpress take one. The parser of addresses that RSSHub uses, as a
# browser's does, takes any number of slashes or backslashes after the scheme, and leaves tabs and
# line breaks out.
WRITTEN_ADDRESS = re.compile(r"https?:[/\\]*([^/\\?#]*)", re.IGNORECASE)
LEFT_OUT_OF_ADDRESSES = re.compile(r"[\t\n\r]")
AUTHORITY_END = re.compile(r"[/\\?#]")
# Slashes that a host may follow in a part, as one written after the scheme RSSHub gives it, or
# as an address that keeps the scheme of the page it is read on (//host), and that the parser
# passes over.
AUTHORITY_START = "/\\"
# Routes that take a host without its scheme, by the part that holds it: a host, with a user before
# it and a port after it as an address may have them; or an account on a server, user@server, of
# which RSSHub asks the server. Read from RSSHub's routes that ALLOW_USER_SUPPLY_UNSAFE_DOMAIN
# opens to any host, and its routes that take any host whatever that setting says (/maccms).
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


def host_of(authority: str) -> str:
    # The host of an address's authority: after its user, without its port or brackets.
    host = authority.rpartition(USER_APART)[2]
    if host.startswith(OPENING_BRACKET):
        return host.removeprefix(OPENING_BRACKET).partition(CLOSING_BRACKET)[0]
    return host.partition(PORT_APART)[0]


def named_hosts(route: str) -> list[str]:
    # The hosts a route names for RSSHub to fetch from: those of the addresses it writes with a
    # scheme, those the parts of the routes that take a host or an account hold, and those RSSHub
    # makes of the domain that a route of a site that takes one has in its query.
    path, _, query = route.partition(QUERY_START)
    read = LEFT_OUT_OF_ADDRESSES.sub("", read_through(route))
    written = [host_of(authority) for authority in WRITTEN_ADDRESS.findall(read)]
    hosts = [host_of(read_through(found[1])) for rule in HOST_PARTS if (found := rule.match(path))]
    servers = [
        host_of(server)
        for rule in ACCOUNT_PARTS
        if (found := rule.match(path))
        for server in [piece for piece in read_through(found[1]).split(USER_APART) if piece][1:]
    ]
    asked = parse_qsl(query, keep_blank_values=True)
    domains = [
        made.format(read_through(value))
        for rule, made_of in DOMAIN_QUERIES
        if rule.match(path)
        for name, value in asked
        if (made := made_of.get(name)) is not None
    ]
    return [host for host in [*written, *hosts, *servers, *domains] if host]


def hosts_written_out(path: str) -> list[str]:
    # The hosts the parts of a route would name where RSSHub writes a part where an address's host
    # goes, as many routes write the name of a site's own part (https://<part>.example.com): a
    # part that holds an @, or a /, ?, # or \ that it held escaped, names the host before them,
    # after any slashes it begins with, read as the parser of addresses reads it.
    parts = [LEFT_OUT_OF_ADDRESSES.sub("", read_through(part)) for part in path.split(PART_APART)]
    return [
        host_of(AUTHORITY_END.split(part.lstrip(AUTHORITY_START), maxsplit=1)[0])
        for part in parts
        if USER_APART in part or AUTHORITY_END.search(part)
    ]


def refused_host(route: str) -> str | None:
    # The first host that a route names for RSSHub to fetch from and that is not public. A host
    # the route names is public where it has addresses here, all of them public: one that names
    # nothing here may name another host in RSSHub's container. A host a part names only where
    # RSSHub writes it as one is refused where it has an address here that is not public, as the
    # part is most likely no host at all.
    named = [
        host
        for host in named_hosts(route)
        if not (found := egress.looked_up(host)) or egress.not_public(found)
    ]
    written_out = [
        host
        for host in hosts_written_out(route.partition(QUERY_START)[0])
        if host and egress.not_public(egress.looked_up(host))
    ]
    return next(iter([*named, *written_out]), None)


def asks_full_text(route: str) -> bool:
    asked = parse_qsl(route.partition(QUERY_START)[2], keep_blank_values=True)
    return any(
        name == MODE and read_through(value).casefold() == FULL_TEXT for name, value in asked
    )
