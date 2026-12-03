from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from math import ceil
from threading import Lock

from infonium.accounts.refusal import AccountRefused, RefusalKind

# How many attempts of one name, or from one address, may fail within the window: no more than
# this many wrong passwords are proven for a key in any window.
FAILURES_HELD_BACK = 5
FAILURE_WINDOW = timedelta(minutes=15)
# How often the failures that lie before the window are let go of; they count for nothing
# meanwhile, so that only what they take in memory waits for it.
FORGET_EVERY = timedelta(minutes=1)
SECONDS_A_MINUTE = 60
# How long an attempt that only attempts still under way hold back is asked to wait: a password
# is proven in some 65 ms, a few at a time.
UNDER_WAY_SECONDS = 3
# What a key says before the name or the address it counts, so that a name never counts as an
# address.
NAME_KEY = "name"
ADDRESS_KEY = "address"
KEY_PARTS_APART = "\n"
HELD_BACK = "too many failed attempts: try again in {wait}"
UNDER_WAY = "too many attempts are under way: try again in a moment"
ONE_MINUTE = "1 minute"
MINUTES = "{minutes} minutes"


class HeldBack(AccountRefused):
    # An attempt of a name, or from an address, refused whatever it holds, for the reason given;
    # it may be tried again once the seconds have passed.
    def __init__(self, seconds: int, reason: str) -> None:
        super().__init__(RefusalKind.TOO_MANY_ATTEMPTS, reason)
        self.seconds = seconds


def failures_held(seconds: int) -> HeldBack:
    # An attempt held back by failed ones, for the seconds until enough of them leave the window.
    minutes = ceil(seconds / SECONDS_A_MINUTE)
    wait = ONE_MINUTE if minutes == 1 else MINUTES.format(minutes=minutes)
    return HeldBack(seconds, HELD_BACK.format(wait=wait))


def name_key(folded: str) -> str:
    # The key of the attempts that name an account, by the name's form for comparing.
    return KEY_PARTS_APART.join((NAME_KEY, folded))


def address_key(address: str) -> str:
    # The key of the attempts that come from one client address.
    return KEY_PARTS_APART.join((ADDRESS_KEY, address))


class Throttle:
    # The attempts to sign in, to register and to give an account's password, kept in memory by
    # their keys: those under way, and those that failed, each from when it failed. An attempt
    # fails where it ends in a refusal; one that succeeds, and one that ends in a fault, which
    # says nothing of what it was given, count no longer once they end. An attempt is refused
    # while any of its keys counts FAILURES_HELD_BACK attempts, failed within FAILURE_WINDOW and
    # under way together, as one under way may yet fail; so no more than that many fail within
    # the window, however many arrive together. It is told to wait until enough failures leave
    # the window where they alone hold it back, and a moment where attempts under way do. The
    # requests run in several threads at once, so every reading and change holds the lock.
    def __init__(self, clock: Callable[[], datetime]) -> None:
        self.clock = clock
        self.lock = Lock()
        self.failures: dict[str, list[datetime]] = {}
        self.under_way: Counter[str] = Counter()
        self.forgotten = clock()

    @contextmanager
    def attempting(self, keys: list[str]) -> Iterator[None]:
        # An attempt of the keys, under way while the block runs, unless a key of it is held back.
        self.begin(keys)
        failed = False
        try:
            yield
        except AccountRefused:
            failed = True
            raise
        finally:
            self.end(keys, failed)

    def begin(self, keys: list[str]) -> None:
        now = self.clock()
        with self.lock:
            if now - self.forgotten >= FORGET_EVERY:
                self.forget_past(now)
            failed = {key: self.within_window(key, now) for key in keys}
            # A key counts one failure fewer once the oldest of those that hold it back leaves
            # the window.
            free = [
                kept[len(kept) - FAILURES_HELD_BACK] + FAILURE_WINDOW
                for kept in failed.values()
                if len(kept) >= FAILURES_HELD_BACK
            ]
            if free:
                raise failures_held(ceil((max(free) - now).total_seconds()))
            if any(len(failed[key]) + self.under_way[key] >= FAILURES_HELD_BACK for key in keys):
                raise HeldBack(UNDER_WAY_SECONDS, UNDER_WAY)
            self.under_way.update(keys)

    def end(self, keys: list[str], failed: bool) -> None:
        now = self.clock()
        with self.lock:
            self.under_way -= Counter(keys)
            for key in keys if failed else []:
                self.failures.setdefault(key, []).append(now)

    def within_window(self, key: str, now: datetime) -> list[datetime]:
        # When the key's failures that count now failed, the oldest first.
        return sorted(at for at in self.failures.get(key, []) if now - at < FAILURE_WINDOW)

    def forget_past(self, now: datetime) -> None:
        # Failures before the window count no longer, and keys left without any go.
        recent = {key: self.within_window(key, now) for key in self.failures}
        self.failures = {key: kept for key, kept in recent.items() if kept}
        self.forgotten = now
