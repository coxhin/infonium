"""Look for missing publication dates in saved web pages without fetching them again."""

import logging
import re
from threading import Event

import sqlalchemy
import trafilatura

from infonium.document import HTML_MEDIA_TYPE
from infonium.library import (
    Library,
    LibraryStore,
    OriginKind,
    document_archive,
    document_snapshot,
    document_table,
    item_table,
    kept_document_id,
    media_type_table,
    origin_kind,
    publication_table,
)
from infonium.publication import page_publication

logger = logging.getLogger(__name__)
BATCH = 50


def backfill_publications(store: LibraryStore, stopped: Event) -> None:
    # Work on current linked pages only. A page read by hand today can be the
    # item a subscription lists tomorrow. No reader or writer waits for parsing.
    docs = document_table.c
    noted = publication_table.c
    valid_item = sqlalchemy.func.json_valid(item_table.c.body)
    valid_document = sqlalchemy.func.json_valid(docs.body)
    pages = (
        sqlalchemy.select(docs.owner, docs.id, document_snapshot)
        .select_from(item_table)
        .join(
            document_table,
            (docs.item_id == item_table.c.id)
            & (docs.id == sqlalchemy.case((valid_item, kept_document_id)))
            & (docs.owner == item_table.c.owner),
        )
        .join(media_type_table, media_type_table.c.document_id == docs.id)
        .outerjoin(publication_table, noted.document_id == docs.id)
        .where(
            noted.document_id.is_(None),
            media_type_table.c.media_type == HTML_MEDIA_TYPE,
            sqlalchemy.case((valid_item, origin_kind)).in_(
                [OriginKind.LINK, OriginKind.SUBSCRIBED]
            ),
            sqlalchemy.case((valid_document, document_archive.is_(None))),
        )
        .order_by(docs.id)
        .limit(BATCH)
    )
    after = ""
    while not stopped.is_set():
        with store.every_owner() as owners:
            batch = owners.rows(pages.where(docs.id > after))
        if not batch:
            return
        for owner, document_id, snapshot in batch:
            after = document_id
            if stopped.is_set():
                return
            if not isinstance(snapshot, str) or not re.fullmatch("[0-9a-f]{64}", snapshot):
                continue
            try:
                page = trafilatura.load_html(store.snapshot(snapshot).read_bytes())
                day = page_publication(page) if page is not None else None
                if stopped.is_set():
                    return
                with store.write_transaction(owner) as transaction:
                    # Deletion, release or a fresh reading could have won in the meantime.
                    current = transaction.connection.scalar(
                        pages.where(
                            docs.id == document_id,
                            docs.owner == owner,
                            document_snapshot == snapshot,
                        )
                    )
                    if current is not None:
                        Library(transaction).note_publication(document_id, day)
            except FileNotFoundError:
                continue
            except Exception:
                logger.exception("could not check the publication date of document %s", document_id)
