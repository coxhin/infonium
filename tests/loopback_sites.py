import socket
from collections.abc import Callable

from tests.feed_server import HOST

# The ports of this machine on which the tests of the fetcher program of subscriptions serve their
# sites, or find nothing listening: the instance of RSSHub and a site, the site another server
# beside it, and a port closed. Their stand-in for egress's judgment takes those for public sites,
# as the judgment takes a site of the internet, and judges every other host as egress does, in
# the service's process and in the program alike.
PORT = 9146
SITE_PORT = 9147
CLOSED_PORT = 9149
SITE_PORTS = frozenset({PORT, SITE_PORT, CLOSED_PORT})
# The program as those tests run it: this stand-in in place, then the program itself.
HELD_PROGRAM_MODULE = "tests.feed_program_on_loopback"

Connect = Callable[[str, int, float], socket.socket]


def loopback_sites_judged(judged: Connect) -> Connect:
    def connection(host: str, port: int, limit: float) -> socket.socket:
        # Page subscriptions also reject literal local addresses before fetching.
        if host == "listing.test" and port == PORT:
            return socket.create_connection((HOST, port), limit)
        if host == HOST and port in SITE_PORTS:
            return socket.create_connection((host, port), limit)
        return judged(host, port, limit)

    return connection
