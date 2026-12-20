import argparse
import sys
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from getpass import getpass
from pathlib import Path

import sqlalchemy
from pydantic import ValidationError
from pydantic_settings import SettingsError

from infonium import plugin_manifest
from infonium.accounts.account import Account, AccountStore
from infonium.accounts.invite import (
    DEFAULT_DAYS,
    MOST_DAYS,
    NOTE_CHARACTERS,
    Expired,
    InviteDraft,
    ListedInvite,
    Revoked,
    UsedBy,
)
from infonium.accounts.refusal import AccountRefused
from infonium.library import LIBRARY_FILE, NotInLibrary
from infonium.settings import Settings

# The admin's commands, run beside the service as `uv run --env-file .env infonium …`. They find
# the library where the service does, by INFONIUM_DATA_DIR, and work on its accounts' tables
# alone, never waiting for the lock the service holds on the library. What they give is written
# to standard output, and what they say of it to standard error.
PROGRAM = "infonium"
FAILED = 1
COLUMNS_APART = "\t"
PASSWORD_PROMPT = "Password for {name}: "
AGAIN_PROMPT = "The same password again: "
PASSWORDS_DIFFER = "the two passwords differ"
INPUT_ENDED = "the input ended before the password was given"
NO_LIBRARY = (
    "there is no library in {directory} yet: start infonium with INFONIUM_DATA_DIR naming that"
    " folder first, and it makes one"
)
UNREADABLE_LIBRARY = "{file} is not a library infonium can read: {said}"
ADMIN = "admin"
USER = "user"
WELCOMED = "welcomed"
NOT_WELCOMED = "not welcomed yet"
MADE_ADMIN = "made the account {name}, the admin, which holds the library's items as they stand"
MADE = "made the account {name}"
RESET = "changed the password of {name}, and ended its {sessions} {sessions_word}"
INVITED = "made invite {id}, valid until {expires}"
REVOKED = "revoked invite {id}"
OPEN_STATE = "open"
USED_STATE = "used by {name} at {at}"
EXPIRED_STATE = "expired"
REVOKED_STATE = "revoked at {at}"


class PasswordsDiffer(Exception):
    pass


class NoLibrary(Exception):
    pass


class UnreadableLibrary(Exception):
    pass


def asked_password(name: str) -> str:
    # The password, asked twice without echo; two that differ are refused.
    password = getpass(PASSWORD_PROMPT.format(name=name))
    if getpass(AGAIN_PROMPT) != password:
        raise PasswordsDiffer(PASSWORDS_DIFFER)
    return password


def account_line(account: Account) -> str:
    return COLUMNS_APART.join(
        (
            account.name,
            ADMIN if account.admin else USER,
            account.made.isoformat(),
            WELCOMED if account.welcomed else NOT_WELCOMED,
        )
    )


def state_words(invite: ListedInvite) -> str:
    match invite.state:
        case UsedBy(name=name, at=at):
            return USED_STATE.format(name=name, at=at.isoformat())
        case Revoked(at=at):
            return REVOKED_STATE.format(at=at.isoformat())
        case Expired():
            return EXPIRED_STATE
        case _:
            return OPEN_STATE


def invite_line(invite: ListedInvite) -> str:
    return COLUMNS_APART.join(
        (invite.id, state_words(invite), invite.expires.isoformat(), invite.note)
    )


def say(message: str) -> None:
    print(message, file=sys.stderr)


def add_account(store: AccountStore, arguments: argparse.Namespace) -> None:
    # A name that is not allowed, or taken, is refused before its password is asked for.
    name = store.available_name(str(arguments.name))
    account = store.add(name, asked_password(name), datetime.now(UTC))
    print(account_line(account))
    say((MADE_ADMIN if account.admin else MADE).format(name=account.name))


def reset_password(store: AccountStore, arguments: argparse.Namespace) -> None:
    # A name no account has is refused before a password is asked for.
    name = store.existing_name(str(arguments.name))
    sessions = store.reset_password(name, asked_password(name))
    word = "session" if sessions == 1 else "sessions"
    say(RESET.format(name=name, sessions=sessions, sessions_word=word))


def list_accounts(store: AccountStore, arguments: argparse.Namespace) -> None:
    for account in store.accounts():
        print(account_line(account))


def make_invite(store: AccountStore, arguments: argparse.Namespace) -> None:
    draft = InviteDraft(note=arguments.note, days=arguments.days)
    made = store.make_invite(store.admin().owner, draft, datetime.now(UTC))
    print(made.code)
    say(INVITED.format(id=made.invite.id, expires=made.invite.expires.isoformat()))


def list_invites(store: AccountStore, arguments: argparse.Namespace) -> None:
    for invite in store.invites(datetime.now(UTC)):
        print(invite_line(invite))


def revoke_invite(store: AccountStore, arguments: argparse.Namespace) -> None:
    invite_id = str(arguments.id)
    store.revoke_invite(invite_id, datetime.now(UTC))
    say(REVOKED.format(id=invite_id))


Command = Callable[[AccountStore, argparse.Namespace], None]


def command_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        description="Manage the accounts in INFONIUM_DATA_DIR or check a connector manifest.",
    )
    commands = parser.add_subparsers(required=True, metavar="COMMAND")
    plugin = commands.add_parser("plugin", help="check a plugin package")
    checks = plugin.add_subparsers(required=True, metavar="PLUGIN_COMMAND")
    check = checks.add_parser("check", help="validate a connector manifest")
    check.add_argument("path", type=Path, help="package directory or manifest file")
    check.set_defaults(check_plugin=True)
    account = commands.add_parser("account", help="add, list and reset accounts")
    accounts = account.add_subparsers(required=True, metavar="ACCOUNT_COMMAND")
    add = accounts.add_parser(
        "add",
        help="make an account, asking for its password twice",
        description=(
            "Makes an account of the name, asking for its password twice without echo. The first"
            " account ever made is the admin's and keeps the library's items as they stand."
        ),
    )
    add.add_argument("name")
    add.set_defaults(run=add_account)
    password = accounts.add_parser(
        "password",
        help="give an account a new password and end its sessions",
        description=(
            "Gives the account of the name a new password, asked for twice without echo, and ends"
            " every session of the account."
        ),
    )
    password.add_argument("name")
    password.set_defaults(run=reset_password)
    listing = accounts.add_parser(
        "list", help="list the accounts", description="Lists the accounts."
    )
    listing.set_defaults(run=list_accounts)
    invite = commands.add_parser(
        "invite",
        help="make an invite code, or list or revoke them",
        description=(
            "Without a command, makes an invite code for one registration and prints it: this is"
            " the only time it is shown."
        ),
    )
    invite.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help=f"how many days the code is valid, 1 to {MOST_DAYS} (default {DEFAULT_DAYS})",
    )
    invite.add_argument(
        "--note",
        default="",
        help=f"what the code is for, up to {NOTE_CHARACTERS} characters",
    )
    invite.set_defaults(run=make_invite)
    invites = invite.add_subparsers(metavar="INVITE_COMMAND")
    invite_listing = invites.add_parser(
        "list",
        help="list the invite codes",
        description="Lists the invite codes, the newest first.",
    )
    invite_listing.set_defaults(run=list_invites)
    revoke = invites.add_parser(
        "revoke", help="revoke an open invite code", description="Revokes an open invite code."
    )
    revoke.add_argument("id")
    revoke.set_defaults(run=revoke_invite)
    return parser


def opened_store(directory: Path) -> AccountStore:
    # The accounts of the library the service keeps there; the commands never make a library,
    # and tell a file there that SQLite reads no database in as one.
    library = directory / LIBRARY_FILE
    if not library.is_file():
        raise NoLibrary(NO_LIBRARY.format(directory=directory))
    try:
        return AccountStore(directory)
    except sqlalchemy.exc.DatabaseError as unreadable:
        said = UNREADABLE_LIBRARY.format(file=library, said=unreadable.orig)
        raise UnreadableLibrary(said) from unreadable


def main() -> None:
    arguments = command_parser().parse_args()
    if getattr(arguments, "check_plugin", False):
        plugin_manifest.check(arguments.path)
        return
    run: Command = arguments.run
    try:
        with closing(opened_store(Settings().data_dir)) as store:
            run(store, arguments)
    except (
        AccountRefused,
        NotInLibrary,
        PasswordsDiffer,
        NoLibrary,
        UnreadableLibrary,
        SettingsError,
    ) as refusal:
        say(f"{PROGRAM}: {refusal}")
        sys.exit(FAILED)
    except EOFError:
        say(f"{PROGRAM}: {INPUT_ENDED}")
        sys.exit(FAILED)
    except ValidationError as invalid:
        for problem in invalid.errors():
            say(f"{PROGRAM}: {'.'.join(map(str, problem['loc']))}: {problem['msg']}")
        sys.exit(FAILED)
