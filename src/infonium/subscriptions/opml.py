from xml.etree import ElementTree as ET

import sqlalchemy
from pydantic import BaseModel

from infonium.folder import FolderName, folder_table, subscription_placement_table
from infonium.library import OwnerTransaction
from infonium.subscriptions.feed import NOT_IN_XML
from infonium.subscriptions.page_feed import PageRule
from infonium.subscriptions.subscription import FeedAddress, Subscription, subscription_table


class OpmlFeed(BaseModel):
    address: FeedAddress
    page: PageRule | None = None
    group: FolderName | None = None


def export_opml(transaction: OwnerTransaction) -> bytes:
    # Read the owner's feeds and their current folder names together, including unfiled feeds.
    placements = subscription_placement_table
    rows = transaction.connection.execute(
        sqlalchemy.select(subscription_table.c.body, folder_table.c.name)
        .select_from(
            subscription_table.outerjoin(
                placements,
                (placements.c.subscription_id == subscription_table.c.id)
                & (placements.c.owner == subscription_table.c.owner),
            ).outerjoin(
                folder_table,
                (folder_table.c.id == placements.c.folder_id)
                & (folder_table.c.owner == placements.c.owner),
            )
        )
        .where(subscription_table.c.owner == transaction.owner)
    )
    feeds = [(Subscription.model_validate_json(body), name) for body, name in rows]
    root = ET.Element("opml", version="2.0")
    ET.SubElement(ET.SubElement(root, "head"), "title").text = "infonium"
    body = ET.SubElement(root, "body")
    groups: dict[str, ET.Element] = {}
    # The management list shows the newest feed first. Each group appears with its first feed.
    for feed, name in sorted(feeds, key=lambda pair: (pair[0].added, pair[0].id), reverse=True):
        parent = body
        if name is not None:
            if name not in groups:
                groups[name] = ET.SubElement(body, "outline", text=name)
            parent = groups[name]
        entry = ET.SubElement(parent, "outline", type="rss", text=feed.title or feed.feed)
        if feed.page is not None:
            entry.set("xmlUrl", feed.address)
            entry.set("infoniumPage", feed.page.model_dump_json())
        else:
            entry.set("xmlUrl", feed.feed)
        if feed.site:
            entry.set("htmlUrl", feed.site)
    # Earlier versions could store XML control characters in page titles.
    # Keep the whole export readable even with a legacy value in a folder.
    for outline in body.iter("outline"):
        for key, value in outline.attrib.items():
            outline.set(key, NOT_IN_XML.sub(" ", value))
    xml: bytes = ET.tostring(root, encoding="UTF-8", xml_declaration=True)
    return xml
