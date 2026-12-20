import re
from ipaddress import ip_address

from lxml import etree

from infonium import egress
from infonium.htmlpage import SHOWN_TEXT
from infonium.subscriptions.feed import ADDRESS_CHARACTERS, NOT_IN_XML, web_addresses
from infonium.subscriptions.route_hosts import parsed

ESCAPED_BYTE = re.compile(r"%[0-9a-fA-F]{2}")


def link_key(address: str) -> str:
    # Compare equivalent escapes without changing the URL sent to a site.
    # In particular an escaped slash must stay distinct from a path separator.
    return ESCAPED_BYTE.sub(lambda match: match[0].upper(), address)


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


def text_of(node: etree._Element | None) -> str:
    if node is None:
        return ""
    # Character references are expanded by the HTML parser. Their values
    # must be safe for XML even when the original bytes were already clean.
    for value in ("".join(SHOWN_TEXT(node)), node.get("aria-label", ""), node.get("title", "")):
        if text := " ".join(NOT_IN_XML.sub(" ", value).split()):
            return text
    return ""


def first(node: etree._Element, tags: tuple[str, ...]) -> etree._Element | None:
    return next(node.iter(*tags), None)


HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")


def article_link(
    item: etree._Element,
    base: str,
    *,
    title: etree._Element | None = None,
    link: etree._Element | None = None,
) -> tuple[str, str] | None:
    heading = title if title is not None else first(item, HEADINGS)
    if link is None and heading is not None:
        link = first(heading, ("a",))
        if link is None and heading is not item:
            for parent in heading.iterancestors():
                if parent.tag == "a":
                    link = parent
                    break
                if parent is item:
                    break
    if link is None:
        link = next((a for a in item.iter("a") if text_of(a)), first(item, ("a",)))
    if link is None:
        return None
    target = page_link(link.get("href", ""), base)
    text = text_of(heading) or (text_of(link) if title is None else "")
    return (text, target) if text and target else None
