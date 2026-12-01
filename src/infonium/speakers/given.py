import sqlalchemy
from pydantic import BaseModel

from infonium.document import Document, Naming, Speaker, SpeakerId, SpeakerName
from infonium.library import (
    Library,
    NotInLibrary,
    OwnerTransaction,
    document_table,
    holds_document,
    metadata,
)
from infonium.speakers.carrying import same_speakers

GIVEN_NAME_FORMAT = 1

# The names the reader gave speakers, each with the document it was given in, numbered in the
# order they were given.
given_name_table = sqlalchemy.Table(
    "given_name",
    metadata,
    sqlalchemy.Column("number", sqlalchemy.Integer, primary_key=True),
    sqlalchemy.Column(
        "document_id",
        sqlalchemy.String,
        sqlalchemy.ForeignKey(document_table.c.id),
        nullable=False,
        index=True,
    ),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)


class GivenName(BaseModel):
    document: str
    speaker: SpeakerId
    name: SpeakerName


class GivenNames:
    # The names the owner gave the speakers of their recordings.
    def __init__(self, transaction: OwnerTransaction) -> None:
        self.connection = transaction.connection
        self.owner = transaction.owner
        self.library = Library(transaction)

    def of_item(self, item_id: str) -> list[GivenName]:
        # Those given in any document the item was read into, in the order they were given.
        rows = self.connection.execute(
            sqlalchemy.select(given_name_table.c.body)
            .join(document_table, document_table.c.id == given_name_table.c.document_id)
            .where(given_name_table.c.owner == self.owner, document_table.c.item_id == item_id)
            .order_by(given_name_table.c.number)
        ).scalars()
        return [GivenName.model_validate_json(body) for body in rows]

    def give(self, document_id: str, speaker: SpeakerId, name: SpeakerName) -> Document:
        # A speaker of the document an item holds is given a name, whatever they went by. One of
        # an earlier reading keeps the name it has.
        document = self.library.owned_document(document_id)
        if speaker not in document.speakers:
            raise NotInLibrary(f"document {document_id} has no speaker {speaker}")
        if not holds_document(self.library.item(document.item_id), document_id):
            raise NotInLibrary(f"document {document_id} is an earlier reading of its item")
        given = GivenName(document=document_id, speaker=speaker, name=name)
        self.connection.execute(
            sqlalchemy.insert(given_name_table).values(
                document_id=document_id,
                owner=self.owner,
                format=GIVEN_NAME_FORMAT,
                body=given.model_dump_json(),
            )
        )
        named = Speaker(name=name, naming=Naming.GIVEN)
        self.library.keep_speakers(document_id, {**document.speakers, speaker: named})
        return self.library.owned_document(document_id)

    def carry(self, item_id: str, document_id: str) -> None:
        # The speakers of a document the item is read into have the names the reader gave the same
        # speakers in whichever documents it was read into, the one given last where there are
        # several.
        given = self.of_item(item_id)
        if not given:
            return
        document = self.library.owned_document(document_id)
        same = {
            earlier: same_speakers(self.library.owned_document(earlier), document)
            for earlier in {name.document for name in given}
        }
        carried = {
            same[name.document][name.speaker]: Speaker(name=name.name, naming=Naming.GIVEN)
            for name in given
            if name.speaker in same[name.document]
        }
        self.library.keep_speakers(document_id, {**document.speakers, **carried})
