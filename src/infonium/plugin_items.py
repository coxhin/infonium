"""Version 1 of the connector API for links, their reading status and cited overviews."""

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from math import ceil
from threading import Lock
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.dialects import sqlite

from infonium.digest import Digest, DigestView, digest_view
from infonium.intake import Intake, LinkImport
from infonium.library import (
    AttemptKind,
    Failed,
    Holding,
    Item,
    Library,
    OwnerTransaction,
    Read,
    ReadingKind,
    attempt_kind,
    item_identity,
    item_table,
    metadata,
    missing_item,
    reading_kind,
)
from infonium.marks import Marks
from infonium.plugin_auth import PluginGrant, plugin_access
from infonium.recipe import DigestStyle

Submitting = Annotated[PluginGrant, Depends(plugin_access("items:submit"))]
Reading = Annotated[PluginGrant, Depends(plugin_access("items:read"))]
Writing = Annotated[PluginGrant, Depends(plugin_access("digests:write"))]

# A new pairing starts with no submissions. Deleting an item for good also removes every
# receipt, including when a later submission at the same address will have the same item id.
submission = sa.Table(
    "plugin_submission",
    metadata,
    sa.Column("grant_id", sa.String, primary_key=True),
    sa.Column(
        "item_id",
        sa.String,
        sa.ForeignKey(item_table.c.id, ondelete="CASCADE"),
        primary_key=True,
        index=True,
    ),
    sa.Column("owner", sa.String, nullable=False, index=True),
    sa.Column("started", sa.Boolean, nullable=False),
)
# One counter per owner, replaced on their next day of use. Pairing another client or
# restarting the service leaves the day's allowance in effect.
digest_budget = sa.Table(
    "plugin_digest_budget",
    metadata,
    sa.Column("owner", sa.String, primary_key=True),
    sa.Column("day", sa.String, nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
)
MAX_PENDING = 8
MAX_WRITERS = 2


class ConnectorItem(BaseModel):
    id: str
    status: Literal["pending", "ready", "failed"]
    title: str | None
    reader_url: str


def item_view(item: Item) -> ConnectorItem:
    reading = item.reading
    status: Literal["pending", "ready", "failed"] = "pending"
    if isinstance(reading, Read):
        status = "ready"
    elif isinstance(reading.attempt, Failed):
        status = "failed"
    return ConnectorItem(
        id=item.id,
        status=status,
        title=reading.title if isinstance(reading, Read) else None,
        reader_url=f"/#/items/{item.id}",
    )


def busy(message: str, seconds: int = 2) -> HTTPException:
    return HTTPException(
        HTTPStatus.TOO_MANY_REQUESTS, message, headers={"Retry-After": str(seconds)}
    )


def received(transaction: OwnerTransaction, grant: PluginGrant, item_id: str) -> Item:
    receipt = transaction.connection.scalar(
        sa.select(submission.c.item_id).where(
            submission.c.owner == transaction.owner,
            submission.c.grant_id == grant.id,
            submission.c.item_id == item_id,
        )
    )
    if receipt is None or Marks(transaction).is_trashed(item_id):
        raise missing_item(item_id)
    return Library(transaction).item(item_id)


def admit(reader: Intake, grant: PluginGrant, link: LinkImport) -> Item:
    origin = link.origin()
    item_id = item_identity(grant.owner, origin.url)
    with reader.quiesced(), reader.store.write_transaction(grant.owner) as transaction:
        if Marks(transaction).is_trashed(item_id):
            raise missing_item(item_id)
        library = Library(transaction)
        earlier = library.sought(item_id)
        if earlier:
            item = earlier[0]
        else:
            pending = transaction.connection.execute(
                sa.select(sa.func.count())
                .select_from(submission)
                .join(item_table)
                .where(
                    submission.c.owner == grant.owner,
                    submission.c.started.is_(True),
                    item_table.c.owner == grant.owner,
                    reading_kind == ReadingKind.UNREAD,
                    attempt_kind == AttemptKind.UNDERWAY,
                )
            ).scalar_one()
            if pending >= MAX_PENDING:
                raise busy("too many submitted links are still being read")
            item = library.start_item(item_id, origin)
        transaction.connection.execute(
            sqlite.insert(submission)
            .values(grant_id=grant.id, item_id=item_id, owner=grant.owner, started=not earlier)
            .on_conflict_do_nothing()
        )
    if not earlier:
        # Intake resumes an unfinished first reading if the service stops after commit.
        reader.read_in_background(grant.owner, item.id)
    return item


def ready(item: Item) -> Read:
    if not isinstance(item.reading, Read):
        raise HTTPException(HTTPStatus.CONFLICT, "the item has no readable document yet")
    return item.reading


def reserve_attempt(transaction: OwnerTransaction, limit: int) -> None:
    now = datetime.now(UTC)
    day = now.date()
    row = transaction.connection.execute(
        sa.select(digest_budget.c.day, digest_budget.c.attempts).where(
            digest_budget.c.owner == transaction.owner
        )
    ).one_or_none()
    used = row.attempts if row is not None and row.day == day.isoformat() else 0
    if used >= limit:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        raise busy(
            "the daily connector digest allowance is used", ceil((midnight - now).total_seconds())
        )
    count = sqlite.insert(digest_budget).values(
        owner=transaction.owner, day=day.isoformat(), attempts=used + 1
    )
    transaction.connection.execute(
        count.on_conflict_do_update(
            index_elements=[digest_budget.c.owner],
            set_={"day": count.excluded.day, "attempts": count.excluded.attempts},
        )
    )


class DigestWriters:
    # A library is served by a single process. Limit the work sent to its models by
    # connectors without tying up a request thread while another generation finishes.
    def __init__(self) -> None:
        self.lock = Lock()
        self.owners: set[str] = set()

    @contextmanager
    def writing(self, owner: str) -> Iterator[None]:
        with self.lock:
            if owner in self.owners or len(self.owners) >= MAX_WRITERS:
                raise busy("a connector digest is being written")
            self.owners.add(owner)
        try:
            yield
        finally:
            with self.lock:
                self.owners.remove(owner)


def routes(
    intake: Callable[[], Intake],
    overview: Callable[[str, Holding], Digest],
    daily_limit: Callable[[], int],
) -> APIRouter:
    router = APIRouter(
        prefix="/api/plugins/v1/items",
        tags=["connector items"],
        responses={
            401: {"description": "A valid connector bearer token is required."},
            403: {"description": "The grant lacks the required scope or accounts are disabled."},
            404: {"description": "The requested item or overview is unavailable to this grant."},
        },
    )
    writers = DigestWriters()

    @router.post(
        "",
        responses={
            429: {
                "description": (
                    "Eight connector imports are pending for this owner. "
                    "Retry-After gives the delay in seconds."
                )
            }
        },
    )
    def submit_plugin_item(link: LinkImport, grant: Submitting) -> ConnectorItem:
        """Submit a link using items:submit. Repeated submissions reuse its current reading."""
        return item_view(admit(intake(), grant, link))

    @router.get("/{item_id}")
    def read_plugin_item(item_id: str, grant: Reading) -> ConnectorItem:
        """Read the status and browser link for a submission using items:read."""
        with intake().store.read_transaction(grant.owner) as transaction:
            return item_view(received(transaction, grant, item_id))

    @router.get("/{item_id}/digest")
    def read_plugin_digest(item_id: str, grant: Reading) -> DigestView:
        """Read the saved overview of the current revision using items:read."""
        with intake().store.read_transaction(grant.owner) as transaction:
            reading = received(transaction, grant, item_id).reading
            if isinstance(reading, Read):
                digest = Library(transaction).kept_digest(reading.document, DigestStyle.OVERVIEW)
                if digest is not None:
                    return digest_view(digest)
        raise HTTPException(HTTPStatus.NOT_FOUND, "the item has no overview yet")

    @router.post(
        "/{item_id}/digest",
        responses={
            409: {"description": "The item has no readable revision or its revision changed."},
            429: {
                "description": (
                    "The daily allowance or a concurrent writer limit was reached. "
                    "Retry-After gives the delay in seconds."
                )
            },
            502: {"description": "The model could not write an overview."},
        },
    )
    def write_plugin_digest(item_id: str, grant: Writing) -> DigestView:
        """Ensure a cited overview using digests:write and the owner's reading preferences."""
        store = intake().store
        with ExitStack() as work:
            with store.write_transaction(grant.owner) as transaction:
                library = Library(transaction)
                reading = ready(received(transaction, grant, item_id))
                kept = library.kept_digest(reading.document, DigestStyle.OVERVIEW)
                if kept is not None:
                    return digest_view(kept)
                work.enter_context(writers.writing(grant.owner))
                holding = library.holding(item_id)
                reserve_attempt(transaction, daily_limit())
            digest = overview(grant.owner, holding)
            with store.write_transaction(grant.owner) as transaction:
                current = ready(received(transaction, grant, item_id))
                if current.document != reading.document:
                    raise HTTPException(HTTPStatus.CONFLICT, "the item's revision changed")
                library = Library(transaction)
                # The reader may have written their own overview while the model was answering.
                kept = library.kept_digest(current.document, DigestStyle.OVERVIEW)
                if kept is not None:
                    return digest_view(kept)
                library.keep_digest(digest)
                return digest_view(digest)

    return router
