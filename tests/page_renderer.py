import socket
import sys
from unittest.mock import patch

from infonium import egress
from infonium.browser import main
from infonium.egress import public_connection
from tests.feed_server import HOST

# Only this test's listing site stands in for a public site. Every other connection,
# including the script's redirect to this machine, still goes through egress.


def listing(host: str, port: int, limit: float) -> socket.socket:
    if host == "listing.test" and port == site_port:
        return socket.create_connection((HOST, port), limit)
    return public_connection(host, port, limit)


if __name__ == "__main__":
    site_port = int(sys.argv.pop(1))
    with patch.object(egress, "public_connection", listing):
        main()
