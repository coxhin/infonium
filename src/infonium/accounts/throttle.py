from collections.abc import Callable
from datetime import datetime, timedelta
from math import ceil
from threading import Lock

from pydantic import AwareDatetime, BaseModel

from infonium.accounts.refusal import AccountRefused, RefusalKind

# How many attempts of one name, or from one address, may begin within the window and not
# succeed: no more than this many wrong passwords are proven for a key in any window.
FAILURES_HELD_BACK = 5
FAILURE_WINDOW = timedelta(minutes=15)
# How often the attempts that lie before the window are let go of; they count for nothing
# meanwhile, so that only what they take in memory waits for it.
FORGET_EVERY = timedelta(minutes=1)
SECONDS_A_MINUTE = 60
# What a key says before the name or the address it counts, so that a name never counts as an
# address.
NAME_KEY = "name"
ADDRESS_KEY = "address"
KEY_PARTS_APART = "\n"
HELD_BACK = "too many failed attempts: try again in {wait}"
ONE_MINUTE = "1 minute"
MINUTES = "{minutes} minutes"


class HeldBack(AccountRefused):
    # An attempt of a name, or from an address, that failed too often lately, refused whatever
    # it holds; it may be tried again once the seconds have passed.
    def __init__(self, seconds: int) -> None:
        minutes = ceil(seconds / SECONDS_A_MINUTE)
        wait = ONE_MINUTE if minutes == 1 else MINUTES.format(minutes=minutes)
        super().__init__(RefusalKind.TOO_MANY_ATTEMPTS, HELD_BACK.format(wait=wait))
        self.seconds = seconds


class Attempt(BaseModel):
    # An attempt begun: the keys it counts toward, and when it began.
    keys: list[str]
    began: AwareDatetime


def name_key(folded: str) -> str:
    # The key of the attempts that name an account, by the name's form for comparing.
    return KEY_PARTS_APART.join((NAME_KEY, folded))


def address_key(address: str) -> str:
    # The key of the attempts that come from one client address.
    return KEY_PARTS_APART.join((ADDRESS_KEY, address))


class Throttle:
    # The attempts to sign in, to register and to give an account's password, kept in memory by
    # their keys. An attempt counts from when it begins, before its password is proven, until it
    # succeeds, so that attempts that arrive together are counted alike; one that fails counts
    # for FAILURE_WINDOW. An attempt is refused while any of its keys counts FAILURES_HELD_BACK
    # attempts begun within the window. The requests run in several threads at once, so every
    # reading and change holds the lock.
    def __init__(self, clock: Callable[[], datetime]) -> None:
        self.clock = clock
        self.lock = Lock()
        self.attempts: dict[str, list[datetime]] = {}
        self.forgotten = clock()

    def attempt(self, keys: list[str]) -> Attempt:
        # The attempt, counted, unless a key of it counts too many already.
        now = self.clock()
        with self.lock:
            if now - self.forgotten >= FORGET_EVERY:
                self.forget_past(now)
            counted = {key: self.within_window(key, now) for key in keys}
            # A key counts one attempt fewer once the oldest of those that hold it back leaves
            # the window.
            free = [
                kept[len(kept) - FAILURES_HELD_BACK] + FAILURE_WINDOW
                for kept in counted.values()
                if len(kept) >= FAILURES_HELD_BACK
            ]
            if free:
                raise HeldBack(ceil((max(free) - now).total_seconds()))
            for key in keys:
                self.attempts[key] = [*counted[key], now]
        return Attempt(keys=keys, began=now)

    def forgive(self, attempt: Attempt) -> None:
        # The attempt succeeded, and counts no longer.
        with self.lock:
            for key in attempt.keys:
                kept = self.attempts.get(key, [])
                if attempt.began in kept:
                    kept.remove(attempt.began)

    def within_window(self, key: str, now: datetime) -> list[datetime]:
        # The beginnings of the key's attempts that count now, the oldest first.
        return sorted(at for at in self.attempts.get(key, []) if now - at < FAILURE_WINDOW)

    def forget_past(self, now: datetime) -> None:
        # Attempts that began before the window count no longer, and keys left without any go.
        recent = {key: self.within_window(key, now) for key in self.attempts}
        self.attempts = {key: kept for key, kept in recent.items() if kept}
        self.forgotten = now
