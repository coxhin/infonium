# Reading marks and the trash. An item has the mark later or the mark archive, or none, and
# keeps when it was marked, which orders the lists of each mark. An item moved to the trash is
# in no list but the trash's until it is restored, or until it is deleted for good, by its
# reader or by the service once it has been there TRASH_KEPT. Neither a mark nor the trash
# moves an item out of its folders: restored, an item is back where it was, with its mark.
from datetime import datetime, timedelta
from enum import StrEnum

import sqlalchemy
from pydantic import AwareDatetime, BaseModel

from infonium.library import (
    AcrossOwners,
    Library,
    OwnerTransaction,
    item_table,
    kept_time,
    metadata,
    replacing_insert,
    timestamp_text,
)

# How long an item stays in the trash before the service deletes it for good by itself.
TRASH_KEPT = timedelta(days=30)
# Stored with every row, as the library's tables do.
MARK_FORMAT = 1
TRASH_FORMAT = 1
IN_TRASH = "item {item_id} is in the trash: it is marked only once it is restored"
NOT_IN_TRASH = "item {item_id} is not in the trash: only an item in the trash is deleted for good"
TRASHED_AGAIN = (
    "item {item_id} was moved to the trash again since its time there was found over: it is kept"
    " its whole time from then"
)


class MarkKind(StrEnum):
    LATER = "later"
    ARCHIVE = "archive"


# Each item's reading mark, one at most, and when it was set. An item with no row has none, as
# no item of a library kept before marks has.
reading_mark_table = sqlalchemy.Table(
    "reading_mark",
    metadata,
    sqlalchemy.Column(
        "item_id", sqlalchemy.String, sqlalchemy.ForeignKey(item_table.c.id), primary_key=True
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False, index=True),
    sqlalchemy.Column("mark", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("marked", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)
# The items in the trash: when each was moved there, and whether it was unseen then, for
# moving an item there sees it, and restoring it makes it unseen again. An item with no row is
# not in the trash, as no item of a library kept before the trash is.
trash_table = sqlalchemy.Table(
    "trash",
    metadata,
    sqlalchemy.Column(
        "item_id", sqlalchemy.String, sqlalchemy.ForeignKey(item_table.c.id), primary_key=True
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False, index=True),
    sqlalchemy.Column("trashed", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("unseen", sqlalchemy.Boolean, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)


def outside_trash(
    item_id: sqlalchemy.ColumnElement[str], owner: str | sqlalchemy.ColumnElement[str]
) -> sqlalchemy.ColumnElement[bool]:
    return ~sqlalchemy.exists().where(
        trash_table.c.item_id == item_id, trash_table.c.owner == owner
    )


class ItemInTrash(Exception):
    # An item in the trash takes no mark until it is restored.
    pass


class NotInTrash(Exception):
    # Only an item in the trash is deleted for good.
    pass


class TrashedAgain(Exception):
    # An item the service found over its time in the trash, but restored and moved there again
    # since, is kept its whole time from then.
    pass


class ReadingMark(BaseModel):
    # An item's mark, and when it was set.
    kind: MarkKind
    marked: AwareDatetime


class Marking(BaseModel):
    # An item's mark, with when it was set, or none; and when the item was seen, or none where it
    # was never seen: as they were before an operation that its reader may take back.
    mark: ReadingMark | None
    seen: AwareDatetime | None


class InTrash(BaseModel):
    # When an item was moved to the trash, and when its time there expires, TRASH_KEPT later,
    # and the service deletes it for good by itself.
    trashed: AwareDatetime
    expires: AwareDatetime


class TrashedItem(BaseModel):
    # An item of any owner's in the trash, as the service's own deletion finds it.
    owner: str
    item_id: str
    trashed: AwareDatetime


class Marked(BaseModel):
    # The marks of the owner's items and the items in their trash, as one reading of the
    # library found them.
    marks: dict[str, ReadingMark]
    trash: dict[str, InTrash]


def in_trash(trashed: datetime) -> InTrash:
    return InTrash(trashed=trashed, expires=trashed + TRASH_KEPT)


def every_trashed(every_owner: AcrossOwners) -> list[TrashedItem]:
    # The items of every owner's trash.
    rows = every_owner.rows(
        sqlalchemy.select(trash_table.c.owner, trash_table.c.item_id, trash_table.c.trashed)
    )
    return [
        TrashedItem(owner=owner, item_id=item_id, trashed=kept_time(trashed))
        for owner, item_id, trashed in rows
    ]


class Marks:
    # The reading marks and the trash of one owner's library, read and written in one
    # transaction. What changes them runs in a write transaction, so that what it reads stays as
    # it read it until it has written.
    def __init__(self, transaction: OwnerTransaction) -> None:
        self.connection = transaction.connection
        self.owner = transaction.owner
        self.library = Library(transaction)

    def marked(self) -> Marked:
        marks = self.connection.execute(
            sqlalchemy.select(
                reading_mark_table.c.item_id,
                reading_mark_table.c.mark,
                reading_mark_table.c.marked,
            ).where(reading_mark_table.c.owner == self.owner)
        ).all()
        trash = self.connection.execute(
            sqlalchemy.select(trash_table.c.item_id, trash_table.c.trashed).where(
                trash_table.c.owner == self.owner
            )
        ).all()
        return Marked(
            marks={
                item_id: ReadingMark(kind=MarkKind(mark), marked=kept_time(marked))
                for item_id, mark, marked in marks
            },
            trash={item_id: in_trash(kept_time(trashed)) for item_id, trashed in trash},
        )

    def is_trashed(self, item_id: str) -> bool:
        return (
            self.connection.execute(
                sqlalchemy.select(trash_table.c.item_id).where(
                    trash_table.c.owner == self.owner, trash_table.c.item_id == item_id
                )
            ).first()
            is not None
        )

    def untrashed(self, item_id: str) -> None:
        # Refuses an item of the owner's that is in the trash, and one the library does not hold.
        self.library.item(item_id)
        if self.is_trashed(item_id):
            raise ItemInTrash(IN_TRASH.format(item_id=item_id))

    def mark(self, item_id: str, mark: MarkKind | None, at: datetime) -> Marking:
        # The item takes the mark given at the time given, in place of the one it had, and is
        # seen; or it loses its mark, and stays as seen as it was. Marking it again as it is
        # marked keeps the time it was marked. Its marking as it was before.
        self.untrashed(item_id)
        kept = self.marked().marks.get(item_id)
        before = Marking(mark=kept, seen=self.library.seen_as(self.library.item(item_id)).seen)
        if mark is None:
            self.remove_mark(item_id)
            return before
        if kept is None or kept.kind != mark:
            self.keep_mark(item_id, ReadingMark(kind=mark, marked=at))
        self.library.see(item_id, at)
        return before

    def put_back(self, item_id: str, before: Marking) -> None:
        # The item's mark and when it was seen, put back as they were before an operation that
        # a reader takes back: exactly as given, a mark with the time it was set, and an item
        # never seen with no time.
        self.untrashed(item_id)
        if before.mark is None:
            self.remove_mark(item_id)
        else:
            self.keep_mark(item_id, before.mark)
        self.library.keep_seen(item_id, before.seen)

    def keep_mark(self, item_id: str, mark: ReadingMark) -> None:
        self.connection.execute(
            replacing_insert(
                reading_mark_table,
                {
                    reading_mark_table.c.item_id: item_id,
                    reading_mark_table.c.owner: self.owner,
                    reading_mark_table.c.mark: mark.kind,
                    reading_mark_table.c.marked: timestamp_text(mark.marked),
                    reading_mark_table.c.format: MARK_FORMAT,
                },
            )
        )

    def remove_mark(self, item_id: str) -> None:
        self.connection.execute(
            sqlalchemy.delete(reading_mark_table).where(
                reading_mark_table.c.owner == self.owner, reading_mark_table.c.item_id == item_id
            )
        )

    def trash(self, item_id: str, at: datetime) -> None:
        # The item is moved to the trash at the time given, and seen; one in the trash already
        # stays as it was moved there. Its mark and its folders stay, for its restoring.
        item = self.library.item(item_id)
        if self.is_trashed(item_id):
            return
        unseen = self.library.seen_as(item).seen is None
        self.connection.execute(
            sqlalchemy.insert(trash_table).values(
                {
                    trash_table.c.item_id: item_id,
                    trash_table.c.owner: self.owner,
                    trash_table.c.trashed: timestamp_text(at),
                    trash_table.c.unseen: unseen,
                    trash_table.c.format: TRASH_FORMAT,
                }
            )
        )
        self.library.see(item_id, at)

    def restore(self, item_id: str) -> None:
        # The item leaves the trash as it was when it was moved there: unseen again if it was
        # unseen then. One that is not in the trash stays as it is.
        self.library.item(item_id)
        unseen = self.connection.execute(
            sqlalchemy.select(trash_table.c.unseen).where(
                trash_table.c.owner == self.owner, trash_table.c.item_id == item_id
            )
        ).scalar_one_or_none()
        if unseen is None:
            return
        self.connection.execute(
            sqlalchemy.delete(trash_table).where(
                trash_table.c.owner == self.owner, trash_table.c.item_id == item_id
            )
        )
        if unseen:
            self.library.keep_seen(item_id, None)

    def held_in_trash(self, item_id: str, trashed: datetime | None) -> None:
        # Refuses an item that is not in the trash, as deleting it for good does, and one the
        # library does not hold; and, given when the item was moved to the trash as its time
        # there was found over, one that has been moved there again since.
        self.library.item(item_id)
        kept = self.connection.execute(
            sqlalchemy.select(trash_table.c.trashed).where(
                trash_table.c.owner == self.owner, trash_table.c.item_id == item_id
            )
        ).scalar_one_or_none()
        if kept is None:
            raise NotInTrash(NOT_IN_TRASH.format(item_id=item_id))
        if trashed is not None and kept_time(kept) != trashed:
            raise TrashedAgain(TRASHED_AGAIN.format(item_id=item_id))
