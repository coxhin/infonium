import secrets
from datetime import datetime, timedelta
from hashlib import sha256

import sqlalchemy
from pydantic import BaseModel

from infonium.accounts import account_metadata
from infonium.library import TIMESTAMP, timestamp_text

# The cookie that carries a session's token: over plain HTTP, and over HTTPS under the prefix by
# which a browser takes it from the app's own host alone, secure and for every path, so that no
# other host under the app's domain, as the one that serves kept pages, can set it.
SESSION_COOKIE = "infonium_session"
HOST_ONLY_PREFIX = "__Host-"
SECURE_SESSION_COOKIE = f"{HOST_ONLY_PREFIX}{SESSION_COOKIE}"
# How many random bytes a token holds.
TOKEN_BYTES = 32
# A session lasts this long from its last use, and its use is written down at most this often,
# so that most requests read the library's file and write nothing.
SESSION_LASTS = timedelta(days=30)
USE_WRITTEN_EVERY = timedelta(hours=1)
# Stored with every row, as the library's tables do.
SESSION_FORMAT = 1

# The sessions of every account, each by the SHA-256 of its token: the library never holds a
# token itself, so that a copy of its file signs nobody in.
session_table = sqlalchemy.Table(
    "session",
    account_metadata,
    sqlalchemy.Column("token", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False, index=True),
    sqlalchemy.Column("made", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("used", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
)


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def token_digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


def ran_out(used: datetime, now: datetime) -> bool:
    return now - used >= SESSION_LASTS


class FoundSession(BaseModel):
    # A session that has not run out: its owner, the token that carries it, and whether its use
    # was written down now, when the cookie that carries it is given again, to last as long as
    # the session does.
    owner: str
    token: str
    renewed: bool


class Sessions:
    # The sessions, read and written in one transaction on the library's file.
    def __init__(self, connection: sqlalchemy.Connection) -> None:
        self.connection = connection

    def start(self, owner: str, token: str, now: datetime) -> None:
        # The sessions that ran out unused are removed as one starts, so that the rows of those
        # never used again do not stay.
        kept = self.connection.execute(
            sqlalchemy.select(session_table.c.token, session_table.c.used)
        )
        gone = [digest for digest, used in kept if ran_out(TIMESTAMP.validate_python(used), now)]
        if gone:
            self.connection.execute(
                sqlalchemy.delete(session_table).where(session_table.c.token.in_(gone))
            )
        self.connection.execute(
            sqlalchemy.insert(session_table).values(
                {
                    session_table.c.token: token_digest(token),
                    session_table.c.owner: owner,
                    session_table.c.made: timestamp_text(now),
                    session_table.c.used: timestamp_text(now),
                    session_table.c.format: SESSION_FORMAT,
                }
            )
        )

    def found(self, token: str, now: datetime) -> FoundSession | None:
        # The session of the token, used now; none where there is none, or it ran out, when it
        # is removed.
        digest = token_digest(token)
        row = self.connection.execute(
            sqlalchemy.select(session_table.c.owner, session_table.c.used).where(
                session_table.c.token == digest
            )
        ).one_or_none()
        if row is None:
            return None
        owner, kept = row
        used = TIMESTAMP.validate_python(kept)
        if ran_out(used, now):
            self.end(token)
            return None
        renewed = now - used >= USE_WRITTEN_EVERY
        if renewed:
            self.connection.execute(
                sqlalchemy.update(session_table)
                .where(session_table.c.token == digest)
                .values(used=timestamp_text(now))
            )
        return FoundSession(owner=owner, token=token, renewed=renewed)

    def end(self, token: str) -> None:
        self.connection.execute(
            sqlalchemy.delete(session_table).where(session_table.c.token == token_digest(token))
        )

    def end_every(self, owner: str) -> int:
        # How many sessions of the owner's there were.
        ended = self.connection.execute(
            sqlalchemy.delete(session_table).where(session_table.c.owner == owner)
        )
        return ended.rowcount

    def end_others(self, owner: str, token: str) -> None:
        # Every session of the owner's but the token's.
        self.connection.execute(
            sqlalchemy.delete(session_table).where(
                session_table.c.owner == owner, session_table.c.token != token_digest(token)
            )
        )
