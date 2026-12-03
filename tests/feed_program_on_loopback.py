from unittest.mock import patch

from infonium import egress
from infonium.subscriptions import program
from tests.loopback_sites import loopback_sites_judged

# The fetcher program of subscriptions, run as the tests of the program run it: the sites they
# serve on ports of this machine are taken for public ones, and every other host is judged as
# egress judges it.
if __name__ == "__main__":
    with patch.object(egress, "public_connection", loopback_sites_judged(egress.public_connection)):
        program.main()
