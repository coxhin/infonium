from ipaddress import ip_address

from lxml import etree

from infonium import egress
from infonium.subscriptions.feed import ADDRESS_CHARACTERS, web_addresses
from infonium.subscriptions.route_hosts import parsed


def page_link(address: str, base: str) -> str | None:
    # Resolve as a browser would, including unusual forms of literal IP addresses. This
    # filters obvious local links from the preview. Egress judges the actual connection
    # afresh when reading a posting, including every DNS result and redirect.
    if not address.strip() or address.lstrip().startswith("#"):
        return None
    for resolved in web_addresses([address], base):
        url = parsed(resolved)
        if url is None or url.username or url.password:
            continue
        host = url.hostname.strip("[]").rstrip(".")
        if not host or host == "localhost" or host.endswith((".localhost", ".local")):
            continue
        try:
            literal = ip_address(host)
        except ValueError:
            pass
        else:
            if not egress.is_public(literal, ()):
                continue
        url.hash = ""
        if len(url.href) <= ADDRESS_CHARACTERS:
            return url.href
    return None


def page_base(tree: etree._Element, address: str) -> str:
    base = tree.find(".//base[@href]")
    if base is None:
        return address
    return page_link(base.get("href", ""), address) or address
