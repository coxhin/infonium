import secrets
from datetime import datetime, timedelta
from enum import StrEnum
from hashlib import sha256
from typing import Annotated, Literal

import sqlalchemy
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from infonium.accounts import account_metadata
from infonium.accounts.refusal import AccountRefused, RefusalKind
from infonium.document import Tagged
from infonium.library import NotInLibrary, timestamp_text

# A code is Crockford's base32, the digits and the letters but I, L, O and U: sixteen of them,
# 80 random bits, in four groups parted by hyphens.
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 16
GROUP_LENGTH = 4
GROUPS_APART = "-"
# A code is read as Crockford's base32 reads it: in either case, I and L as 1, O as 0, and
# without the hyphens and spaces typed between its groups.
READ_AS = str.maketrans({"I": "1", "L": "1", "O": "0", GROUPS_APART: None})
# How many random bytes an invite's id holds; the id is no part of its code.
INVITE_ID_BYTES = 6
# How long a code is valid by default, and at most, and how long its note may be.
DEFAULT_DAYS = 7
MOST_DAYS = 365
NOTE_CHARACTERS = 200
# Stored with every row, as the library's tables do.
INVITE_FORMAT = 1
UNKNOWN_CODE = "no invite code is known by these characters"
USED_CODE = "the invite code was used already"
EXPIRED_CODE = "the invite code has expired"
REVOKED_CODE = "the invite code was revoked"
CODE_NOT_OPEN = "only an open invite code can be revoked, and this one is {state}"


class InviteStateKind(StrEnum):
    OPEN = "open"
    USED = "used"
    EXPIRED = "expired"
    REVOKED = "revoked"


class Open(Tagged):
    # The code may make an account until it expires.
    kind: Literal[InviteStateKind.OPEN] = InviteStateKind.OPEN


class Used(Tagged):
    # The code made the account of this owner, at this time.
    kind: Literal[InviteStateKind.USED] = InviteStateKind.USED
    owner: str
    at: AwareDatetime


class Expired(Tagged):
    # The code was not used before it expired; it is never kept so, only told.
    kind: Literal[InviteStateKind.EXPIRED] = InviteStateKind.EXPIRED


class Revoked(Tagged):
    kind: Literal[InviteStateKind.REVOKED] = InviteStateKind.REVOKED
    at: AwareDatetime


class Invite(BaseModel):
    # An invite code as the library keeps it: never the code itself, only its hash, beside the
    # row.
    id: str
    note: str
    made: AwareDatetime
    expires: AwareDatetime
    state: Annotated[Open | Used | Revoked, Field(discriminator="kind")]


# How many days a new code is valid, and the note the admin keeps with it.
InviteDays = Annotated[int, Field(ge=1, le=MOST_DAYS)]
InviteNote = Annotated[str, StringConstraints(max_length=NOTE_CHARACTERS)]
# A code as typed is no longer than it is written, with its groups parted; what is typed before
# or after it is not counted.
WRITTEN_CODE_CHARACTERS = CODE_LENGTH + CODE_LENGTH // GROUP_LENGTH - 1
InviteCode = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=WRITTEN_CODE_CHARACTERS)
]


class InviteDraft(BaseModel):
    note: InviteNote = ""
    days: InviteDays = DEFAULT_DAYS


# What an invite is now: its state as kept, but an open one past its expiry, expired.
InviteState = Open | Used | Expired | Revoked


class UsedBy(Tagged):
    # The code made the account of this name, at this time.
    kind: Literal[InviteStateKind.USED] = InviteStateKind.USED
    name: str
    at: AwareDatetime


class ListedInvite(BaseModel):
    # An invite as the admin's list shows it, with what it is now: a used one by the name of the
    # account it made.
    id: str
    note: str
    made: AwareDatetime
    expires: AwareDatetime
    state: Annotated[Open | UsedBy | Expired | Revoked, Field(discriminator="kind")]


class NewInvite(BaseModel):
    # An invite just made, and its code, which nothing keeps.
    code: str
    invite: ListedInvite


# The invite codes the admin made: by an id of their own, the admin's owner id and the SHA-256
# of the code as read.
invite_table = sqlalchemy.Table(
    "invite",
    account_metadata,
    sqlalchemy.Column("id", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("owner", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("code", sqlalchemy.String, nullable=False, unique=True),
    sqlalchemy.Column("made", sqlalchemy.String, nullable=False),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)


def new_code() -> str:
    letters = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return GROUPS_APART.join(
        letters[start : start + GROUP_LENGTH] for start in range(0, CODE_LENGTH, GROUP_LENGTH)
    )


def code_digest(typed: str) -> str:
    # The hash of a code as typed, read as its alphabet reads it, whatever its case and the
    # hyphens and spaces in it.
    read = "".join(typed.split()).upper().translate(READ_AS)
    return sha256(read.encode()).hexdigest()


def new_invite_id() -> str:
    return secrets.token_hex(INVITE_ID_BYTES)


def new_invite(draft: InviteDraft, now: datetime) -> Invite:
    return Invite(
        id=new_invite_id(),
        note=draft.note,
        made=now,
        expires=now + timedelta(days=draft.days),
        state=Open(),
    )


def state_now(invite: Invite, now: datetime) -> InviteState:
    match invite.state:
        case Open() if now >= invite.expires:
            return Expired()
        case _:
            return invite.state


def usable_invite(found: list[Invite], now: datetime) -> Invite:
    # The invite of a code, where it may make an account now; one that may not is refused with
    # why.
    if not found:
        raise AccountRefused(RefusalKind.INVITE_UNKNOWN, UNKNOWN_CODE)
    match state_now(found[0], now):
        case Used():
            raise AccountRefused(RefusalKind.INVITE_USED, USED_CODE)
        case Expired():
            raise AccountRefused(RefusalKind.INVITE_EXPIRED, EXPIRED_CODE)
        case Revoked():
            raise AccountRefused(RefusalKind.INVITE_REVOKED, REVOKED_CODE)
        case _:
            return found[0]


def revoked_invite(invite: Invite, now: datetime) -> Invite:
    # The invite revoked now; only an open one may be.
    state = state_now(invite, now)
    if not isinstance(state, Open):
        raise AccountRefused(RefusalKind.INVITE_NOT_OPEN, CODE_NOT_OPEN.format(state=state.kind))
    return invite.model_copy(update={"state": Revoked(at=now)})


def listed_invite(invite: Invite, names: dict[str, str], now: datetime) -> ListedInvite:
    # The invite as the admin's list shows it, the accounts' names by their owner ids.
    state = state_now(invite, now)
    return ListedInvite(
        id=invite.id,
        note=invite.note,
        made=invite.made,
        expires=invite.expires,
        state=UsedBy(name=names[state.owner], at=state.at) if isinstance(state, Used) else state,
    )


class Invites:
    # The invite codes, read and written in one transaction on the library's file.
    def __init__(self, connection: sqlalchemy.Connection) -> None:
        self.connection = connection

    def keep_new(self, invite: Invite, code: str, owner: str) -> None:
        self.connection.execute(
            sqlalchemy.insert(invite_table).values(
                {
                    invite_table.c.id: invite.id,
                    invite_table.c.owner: owner,
                    invite_table.c.code: code_digest(code),
                    invite_table.c.made: timestamp_text(invite.made),
                    invite_table.c.format: INVITE_FORMAT,
                    invite_table.c.body: invite.model_dump_json(),
                }
            )
        )

    def keep(self, invite: Invite) -> None:
        # In place of the invite of its id, whose code stays.
        self.connection.execute(
            sqlalchemy.update(invite_table)
            .where(invite_table.c.id == invite.id)
            .values(body=invite.model_dump_json())
        )

    def with_code(self, typed: str) -> list[Invite]:
        # The invite of the code typed, if there is one.
        bodies = self.connection.execute(
            sqlalchemy.select(invite_table.c.body).where(invite_table.c.code == code_digest(typed))
        ).scalars()
        return [Invite.model_validate_json(body) for body in bodies]

    def of_id(self, invite_id: str) -> Invite:
        body = self.connection.execute(
            sqlalchemy.select(invite_table.c.body).where(invite_table.c.id == invite_id)
        ).scalar_one_or_none()
        if body is None:
            raise NotInLibrary(f"invite {invite_id} is not in the library")
        return Invite.model_validate_json(body)

    def listed(self) -> list[Invite]:
        # Every invite, the one made last first.
        bodies = self.connection.execute(
            sqlalchemy.select(invite_table.c.body).order_by(invite_table.c.made.desc())
        ).scalars()
        return [Invite.model_validate_json(body) for body in bodies]
