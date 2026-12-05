import secrets
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from threading import BoundedSemaphore
from typing import Annotated, Final
from uuid import uuid4

import sqlalchemy
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from pydantic import AwareDatetime, BaseModel, StringConstraints

from infonium.accounts import account_metadata
from infonium.accounts.invite import (
    InviteCode,
    InviteDraft,
    Invites,
    ListedInvite,
    NewInvite,
    Used,
    listed_invite,
    new_code,
    new_invite,
    revoked_invite,
    usable_invite,
)
from infonium.accounts.refusal import AccountRefused, RefusalKind
from infonium.accounts.session import FoundSession, Sessions
from infonium.accounts.throttle import Throttle, address_key, name_key
from infonium.library import (
    BEGIN_WRITING,
    CONNECT,
    LIBRARY_FILE,
    LOCAL_OWNER,
    NotInLibrary,
    OwnerTransaction,
    set_up_connection,
)
from infonium.preferences import Chosen, PreferenceShelf
from infonium.words import InterfaceLanguage

# A name is 2 to 32 characters, each a letter of any script, a mark that some scripts write
# their letters with, a decimal digit or one of three signs; names are told apart by their form
# after NFKC and casefolding.
LEAST_NAME_CHARACTERS = 2
MOST_NAME_CHARACTERS = 32
NAME_CATEGORY_CLASSES = frozenset({"L", "M"})
DIGIT_CATEGORY = "Nd"
NAME_SIGNS = "_-."
COMPARED_FORM: Final = "NFKC"
LEAST_PASSWORD_CHARACTERS = 8
MOST_PASSWORD_CHARACTERS = 256
# Hashing a password with argon2-cffi's parameters takes 64 MiB for some 65 ms, so only so many
# are hashed or proven at once, however many sign-ins arrive together.
HASHES_AT_ONCE = 4
# Stored with every row, as the library's tables do.
ACCOUNT_FORMAT = 1
# A password is proven once more where the hash it was proven against changed during the proof,
# as another sign-in that made it again with new parameters changes it, against the new hash.
MOST_PROOFS = 2

WRONG_NAME_OR_PASSWORD = "the name or the password is wrong"
NAME_RULE = (
    f"a name is {LEAST_NAME_CHARACTERS} to {MOST_NAME_CHARACTERS} characters: letters of any"
    f" script, digits and the signs {' '.join(NAME_SIGNS)}"
)
SHORT_PASSWORD = f"a password is at least {LEAST_PASSWORD_CHARACTERS} characters"
LONG_PASSWORD = f"a password is at most {MOST_PASSWORD_CHARACTERS} characters"
TAKEN_NAME = "the name {name} is taken"
WRONG_CURRENT_PASSWORD = "the current password is wrong"
NO_ADMIN = "there is no admin yet: make one with `infonium account add NAME`"
NO_SUCH_NAME = "no account is named {name}"

# The accounts, by their owner ids, each name's form for comparing once among them.
account_table = sqlalchemy.Table(
    "account",
    account_metadata,
    sqlalchemy.Column("owner", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("folded", sqlalchemy.String, nullable=False, unique=True),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)

PASSWORDS = PasswordHasher()
hashing = BoundedSemaphore(HASHES_AT_ONCE)

# A name and a password as a request gives them, refused unless they are no longer than either
# may be, before anything is counted or hashed. A string with a limit is read by pydantic as
# text, which a lone surrogate is not, so that one is refused as well.
AccountName = Annotated[str, StringConstraints(max_length=MOST_NAME_CHARACTERS)]
Password = Annotated[str, StringConstraints(max_length=MOST_PASSWORD_CHARACTERS)]


class Account(BaseModel):
    # An account: the owner id that the library's rows carry, its name as typed, the hash of its
    # password, whether it is the admin, when it was made, and whether its welcome is behind it.
    owner: str
    name: str
    password_hash: str
    admin: bool
    made: AwareDatetime
    welcomed: bool


class SignIn(BaseModel):
    # What a person signs in with.
    name: AccountName
    password: Password


class Registration(BaseModel):
    # What a person registers with: an invite code, the new account's name and password, and the
    # interface language they see, which becomes the account's.
    invite: InviteCode
    name: AccountName
    password: Password
    interface_language: InterfaceLanguage


class PasswordChange(BaseModel):
    # The password an account has, and the one it is to have.
    current: Password
    new: Password


def folded(name: str) -> str:
    # The form names are compared in: two names are one where these are equal.
    return unicodedata.normalize(
        COMPARED_FORM, unicodedata.normalize(COMPARED_FORM, name).casefold()
    )


def is_name_character(character: str) -> bool:
    category = unicodedata.category(character)
    return (
        category[0] in NAME_CATEGORY_CLASSES
        or category == DIGIT_CATEGORY
        or character in NAME_SIGNS
    )


def allowed_name(name: str) -> str:
    if not LEAST_NAME_CHARACTERS <= len(name) <= MOST_NAME_CHARACTERS or not all(
        is_name_character(character) for character in name
    ):
        raise AccountRefused(RefusalKind.NAME_NOT_ALLOWED, NAME_RULE)
    return name


def allowed_password(password: str) -> str:
    if len(password) < LEAST_PASSWORD_CHARACTERS:
        raise AccountRefused(RefusalKind.PASSWORD_TOO_SHORT, SHORT_PASSWORD)
    if len(password) > MOST_PASSWORD_CHARACTERS:
        raise AccountRefused(RefusalKind.PASSWORD_TOO_LONG, LONG_PASSWORD)
    return password


def password_hash(password: str) -> str:
    with hashing:
        return PASSWORDS.hash(password)


def proven(hashed: str, password: str) -> bool:
    # Whether the password is the one the hash was made of; argon2-cffi tells one that is not by
    # raising.
    with hashing:
        try:
            return PASSWORDS.verify(hashed, password)
        except VerifyMismatchError:
            return False


class Accounts:
    # The accounts, read and written in one transaction on the library's file.
    def __init__(self, connection: sqlalchemy.Connection) -> None:
        self.connection = connection

    def every(self) -> list[Account]:
        # The accounts, the one made first first.
        bodies = self.connection.execute(sqlalchemy.select(account_table.c.body)).scalars()
        return sorted(
            (Account.model_validate_json(body) for body in bodies), key=lambda kept: kept.made
        )

    def owned(self, owner: str) -> Account:
        body = self.connection.execute(
            sqlalchemy.select(account_table.c.body).where(account_table.c.owner == owner)
        ).scalar_one_or_none()
        if body is None:
            raise NotInLibrary(f"no account has the owner id {owner}")
        return Account.model_validate_json(body)

    def named(self, name: str) -> list[Account]:
        # The account of the name, compared as names are, if there is one.
        bodies = self.connection.execute(
            sqlalchemy.select(account_table.c.body).where(account_table.c.folded == folded(name))
        ).scalars()
        return [Account.model_validate_json(body) for body in bodies]

    def refuse_taken(self, name: str) -> None:
        if self.named(name):
            raise AccountRefused(RefusalKind.NAME_TAKEN, TAKEN_NAME.format(name=name))

    def make(self, account: Account) -> None:
        self.refuse_taken(account.name)
        self.connection.execute(
            sqlalchemy.insert(account_table).values(
                {
                    account_table.c.owner: account.owner,
                    account_table.c.folded: folded(account.name),
                    account_table.c.format: ACCOUNT_FORMAT,
                    account_table.c.body: account.model_dump_json(),
                }
            )
        )

    def keep(self, account: Account) -> None:
        # In place of the account of its owner id, whose name stays.
        self.connection.execute(
            sqlalchemy.update(account_table)
            .where(account_table.c.owner == account.owner)
            .values(body=account.model_dump_json())
        )

    def keep_password_hash(self, owner: str, hashed: str) -> None:
        self.keep(self.owned(owner).model_copy(update={"password_hash": hashed}))


class AccountStore:
    # The accounts, their sessions and the invite codes, in tables of the library's file, worked
    # on apart from the library: by the service, which holds the library's lock, and by the
    # admin's commands while it runs, which never take it. Each operation is a transaction of
    # its own, and one that reads, decides and writes holds the file for writing from its start.
    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.engine = sqlalchemy.create_engine(f"sqlite:///{directory / LIBRARY_FILE}")
        sqlalchemy.event.listen(self.engine, CONNECT, set_up_connection)
        account_metadata.create_all(self.engine)
        # A hash of no password anyone has, proven against for a name that has no account, so
        # that a wrong name takes as long to refuse as a wrong password.
        self.unknown_hash = password_hash(secrets.token_urlsafe())

    @contextmanager
    def transaction(self) -> Iterator[sqlalchemy.Connection]:
        with self.engine.begin() as connection:
            yield connection

    @contextmanager
    def write_transaction(self) -> Iterator[sqlalchemy.Connection]:
        with self.engine.begin() as connection:
            connection.exec_driver_sql(BEGIN_WRITING)
            yield connection

    def close(self) -> None:
        self.engine.dispose()

    def accounts(self) -> list[Account]:
        with self.transaction() as connection:
            return Accounts(connection).every()

    def account(self, owner: str) -> Account:
        with self.transaction() as connection:
            return Accounts(connection).owned(owner)

    def admin(self) -> Account:
        admins = [account for account in self.accounts() if account.admin]
        if not admins:
            raise NotInLibrary(NO_ADMIN)
        return admins[0]

    def available_name(self, name: str) -> str:
        # The name, where an account may be made of it now: one allowed, and no account's.
        allowed_name(name)
        with self.transaction() as connection:
            Accounts(connection).refuse_taken(name)
        return name

    def existing_name(self, name: str) -> str:
        # The name, where an account has it now.
        with self.transaction() as connection:
            if not Accounts(connection).named(name):
                raise NotInLibrary(NO_SUCH_NAME.format(name=name))
        return name

    def add(self, name: str, password: str, now: datetime) -> Account:
        # The first account ever made takes the owner id the library's rows already carry, and is
        # the admin; every later one has an owner id of its own.
        allowed_name(name)
        hashed = password_hash(allowed_password(password))
        with self.write_transaction() as connection:
            accounts = Accounts(connection)
            first = not accounts.every()
            account = Account(
                owner=LOCAL_OWNER if first else uuid4().hex,
                name=name,
                password_hash=hashed,
                admin=first,
                made=now,
                welcomed=False,
            )
            accounts.make(account)
        return account

    def sign_in(
        self, signing_in: SignIn, address: str, throttle: Throttle, token: str, now: datetime
    ) -> Account:
        # The account of the name, with a session of the token begun, once the password is
        # proven. A wrong name and a wrong password are refused alike, each after one proof, and
        # are attempts of the name and the address. The session begins only while the account's
        # password is still the one proven, so that a change or a reset made during the proof,
        # which ended the sessions of the password it replaced, is not passed by; where the hash
        # changed meanwhile, the password is proven against the new one.
        with throttle.attempting([name_key(folded(signing_in.name)), address_key(address)]):
            with self.transaction() as connection:
                found = Accounts(connection).named(signing_in.name)
            held = found[0].password_hash if found else self.unknown_hash
            for _ in range(MOST_PROOFS):
                if not proven(held, signing_in.password) or not found:
                    break
                account = found[0]
                rehashed = PASSWORDS.check_needs_rehash(held)
                kept = password_hash(signing_in.password) if rehashed else held
                with self.write_transaction() as connection:
                    accounts = Accounts(connection)
                    stored = accounts.owned(account.owner).password_hash
                    if stored == held:
                        if kept != held:
                            accounts.keep_password_hash(account.owner, kept)
                        Sessions(connection).start(account.owner, token, now)
                        return account
                held = stored
            raise AccountRefused(RefusalKind.WRONG_DETAILS, WRONG_NAME_OR_PASSWORD)

    def register(
        self,
        registration: Registration,
        address: str,
        throttle: Throttle,
        token: str,
        now: datetime,
    ) -> Account:
        # A new account, made by the code, which is used up, in the interface language given,
        # with a session of the token begun: all in one transaction, so that a code makes one
        # account however many ask at once. Every registration is an attempt of the address, so
        # that a refusal counts as a failure.
        with throttle.attempting([address_key(address)]):
            allowed_name(registration.name)
            hashed = password_hash(allowed_password(registration.password))
            with self.write_transaction() as connection:
                invites = Invites(connection)
                invite = usable_invite(invites.with_code(registration.invite), now)
                account = Account(
                    owner=uuid4().hex,
                    name=registration.name,
                    password_hash=hashed,
                    admin=False,
                    made=now,
                    welcomed=False,
                )
                Accounts(connection).make(account)
                used = Used(owner=account.owner, at=now)
                invites.keep(invite.model_copy(update={"state": used}))
                owned = OwnerTransaction(connection=connection, owner=account.owner)
                chosen = Chosen(interface_language=registration.interface_language)
                PreferenceShelf(owned).keep(chosen)
                Sessions(connection).start(account.owner, token, now)
        return account

    def change_password(
        self, owner: str, change: PasswordChange, address: str, throttle: Throttle, token: str
    ) -> None:
        # The account's password becomes the new one once the current one is proven, and its
        # sessions but the token's end. A new password the rules refuse is refused first. Giving
        # the current password is an attempt of the account's name and of the address, as a
        # sign-in is. The new one is kept only while the account's password is still the one
        # proven, so that a reset made during the proof is not undone by the password it
        # replaced; where the hash changed meanwhile, the current password is proven against the
        # new one.
        allowed_password(change.new)
        account = self.account(owner)
        with throttle.attempting([name_key(folded(account.name)), address_key(address)]):
            held = account.password_hash
            for _ in range(MOST_PROOFS):
                if not proven(held, change.current):
                    break
                hashed = password_hash(change.new)
                with self.write_transaction() as connection:
                    accounts = Accounts(connection)
                    stored = accounts.owned(owner).password_hash
                    if stored == held:
                        accounts.keep_password_hash(owner, hashed)
                        Sessions(connection).end_others(owner, token)
                        return
                held = stored
            raise AccountRefused(RefusalKind.WRONG_PASSWORD, WRONG_CURRENT_PASSWORD)

    def reset_password(self, name: str, password: str) -> int:
        # The admin's reset: the account's password becomes the one given, and every session of
        # it ends. How many there were.
        hashed = password_hash(allowed_password(password))
        with self.write_transaction() as connection:
            accounts = Accounts(connection)
            found = accounts.named(name)
            if not found:
                raise NotInLibrary(NO_SUCH_NAME.format(name=name))
            accounts.keep_password_hash(found[0].owner, hashed)
            return Sessions(connection).end_every(found[0].owner)

    def welcome(self, owner: str) -> Account:
        with self.write_transaction() as connection:
            accounts = Accounts(connection)
            account = accounts.owned(owner).model_copy(update={"welcomed": True})
            accounts.keep(account)
        return account

    def session(self, token: str, now: datetime) -> FoundSession | None:
        with self.transaction() as connection:
            return Sessions(connection).found(token, now)

    def end_session(self, token: str) -> None:
        with self.transaction() as connection:
            Sessions(connection).end(token)

    def make_invite(self, owner: str, draft: InviteDraft, now: datetime) -> NewInvite:
        invite = new_invite(draft, now)
        code = new_code()
        with self.transaction() as connection:
            Invites(connection).keep_new(invite, code, owner)
        return NewInvite(code=code, invite=listed_invite(invite, {}, now))

    def invites(self, now: datetime) -> list[ListedInvite]:
        with self.transaction() as connection:
            kept = Invites(connection).listed()
            names = {account.owner: account.name for account in Accounts(connection).every()}
        return [listed_invite(invite, names, now) for invite in kept]

    def revoke_invite(self, invite_id: str, now: datetime) -> None:
        with self.write_transaction() as connection:
            invites = Invites(connection)
            invites.keep(revoked_invite(invites.of_id(invite_id), now))
