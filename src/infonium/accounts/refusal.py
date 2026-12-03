from enum import StrEnum


class RefusalKind(StrEnum):
    # Why an operation on accounts was refused, for a reader to say in its own words.
    ACCOUNTS_OFF = "accounts_off"
    NOT_SIGNED_IN = "not_signed_in"
    WRONG_DETAILS = "wrong_details"
    TOO_MANY_ATTEMPTS = "too_many_attempts"
    INVITE_UNKNOWN = "invite_unknown"
    INVITE_USED = "invite_used"
    INVITE_EXPIRED = "invite_expired"
    INVITE_REVOKED = "invite_revoked"
    INVITE_NOT_OPEN = "invite_not_open"
    NAME_TAKEN = "name_taken"
    NAME_NOT_ALLOWED = "name_not_allowed"
    PASSWORD_TOO_SHORT = "password_too_short"
    PASSWORD_TOO_LONG = "password_too_long"
    WRONG_PASSWORD = "wrong_password"
    NOT_ADMIN = "not_admin"


class AccountRefused(Exception):
    # An operation on accounts that is refused: of a kind, and why, in a sentence.
    def __init__(self, kind: RefusalKind, reason: str) -> None:
        super().__init__(reason)
        self.kind = kind
