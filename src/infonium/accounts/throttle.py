from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from math import ceil
from threading import Lock

from infonium.accounts.refusal import AccountRefused, RefusalKind

# How many failed attempts of one name, or from one address, within the window hold it back,
# and for how long.
FAILURES_HELD_BACK = 5
FAILURE_WINDOW = timedelta(minutes=15)
HELD_BACK_FOR = timedelta(minutes=15)
SECONDS_A_MINUTE = 60
# What a key says before the name or the address it counts, so that a name never counts as an
# address.
NAME_KEY = "name"
ADDRESS_KEY = "address"
KEY_PARTS_APART = "\n"
HELD_BACK = "too many failed attempts: try again in {minutes} minutes"


class HeldBack(AccountRefused):
    # An attempt of a name, or from an address, that failed too often lately, refused whatever
    # it holds; it may be tried again once the seconds have passed.
    def __init__(self, seconds: int) -> None:
        super().__init__(
            RefusalKind.TOO_MANY_ATTEMPTS,
            HELD_BACK.format(minutes=ceil(seconds / SECONDS_A_MINUTE)),
        )
        self.seconds = seconds


def name_key(folded: str) -> str:
    # The key of the attempts that name an account, by the name's form for comparing.
    return KEY_PARTS_APART.join((NAME_KEY, folded))


def address_key(address: str) -> str:
    # The key of the attempts that come from one client address.
    return KEY_PARTS_APART.join((ADDRESS_KEY, address))


class Throttle:
    # The failed attempts to sign in, to register and to give an account's password, kept in
    # memory by their keys. A key that failed FAILURES_HELD_BACK times within FAILURE_WINDOW is
    # held back for HELD_BACK_FOR from its last failure, and its count begins again after. The
    # requests run in several threads at once, so every reading and change holds the lock.
    def __init__(self, clock: Callable[[], datetime]) -> None:
        self.clock = clock
        self.lock = Lock()
        self.failures: dict[str, list[datetime]] = {}
        self.held: dict[str, datetime] = {}

    def check(self, keys: Iterable[str]) -> None:
        # Refuses an attempt of which any key is held back now.
        now = self.clock()
        with self.lock:
            ends = [self.held[key] for key in keys if self.held.get(key, now) > now]
        if ends:
            raise HeldBack(ceil((max(ends) - now).total_seconds()))

    def fail(self, keys: Iterable[str]) -> None:
        now = self.clock()
        with self.lock:
            self.forget_past(now)
            for key in keys:
                recent = [at for at in self.failures.get(key, []) if now - at < FAILURE_WINDOW]
                if len(recent) + 1 >= FAILURES_HELD_BACK:
                    self.held[key] = now + HELD_BACK_FOR
                    self.failures.pop(key, None)
                else:
                    self.failures[key] = [*recent, now]

    def succeed(self, key: str) -> None:
        # An attempt of the key succeeded: its failures so far count no longer.
        with self.lock:
            self.failures.pop(key, None)

    def forget_past(self, now: datetime) -> None:
        # Keys whose failures all lie before the window, and holds that have ended, so that
        # what is kept is what the last window brought.
        self.failures = {
            key: kept
            for key, kept in self.failures.items()
            if any(now - at < FAILURE_WINDOW for at in kept)
        }
        self.held = {key: end for key, end in self.held.items() if end > now}
