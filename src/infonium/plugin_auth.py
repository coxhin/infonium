"""Reader consent and credentials for the versioned connector API."""

import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from enum import StrEnum
from http import HTTPStatus
from time import time
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from starlette.routing import compile_path

from infonium.accounts import account_metadata
from infonium.accounts.account import AccountStore
from infonium.accounts.invite import CODE_ALPHABET, code_digest
from infonium.accounts.session import new_token, token_digest
from infonium.accounts.throttle import HeldBack, Throttle
from infonium.plugin_manifest import ClientId, PluginScope
from infonium.settings import PluginClient

PAIRINGS = "/api/plugins/v1/pairings"
TOKEN = "/api/plugins/v1/token"
MANAGE = "/api/account/plugins"
PAIRING_SECONDS = 600
TOKEN_SECONDS = 30 * 24 * 60 * 60
POLL_INTERVAL = 5
MAX_PENDING_PER_CLIENT = 100

# The routes that consume a grant. The gate matches the method and complete path before
# consulting a session. An unknown operation continues to require ordinary reader credentials.
ITEMS = "/api/plugins/v1/items"
ITEM = ITEMS + "/{item_id}"
DIGEST = ITEM + "/digest"
RESOURCE_SCOPES: dict[tuple[str, str], PluginScope] = {
    ("POST", ITEMS): "items:submit",
    ("GET", ITEM): "items:read",
    ("GET", DIGEST): "items:read",
    ("POST", DIGEST): "digests:write",
}
_RESOURCE_PATHS = [
    (method, compile_path(path)[0], scope) for (method, path), scope in RESOURCE_SCOPES.items()
]


def resource_scope(method: str, path: str) -> PluginScope | None:
    return next(
        (
            scope
            for verb, pattern, scope in _RESOURCE_PATHS
            if method == verb and pattern.fullmatch(path)
        ),
        None,
    )


class Consent(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    CLAIMED = "claimed"


# Approval creates the grant in place. One write transaction covers each decision, redemption
# and revocation, including a revocation made before the connector has collected its token.
table = sa.Table(
    "plugin_pairing",
    account_metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("device", sa.String, unique=True),
    sa.Column("code", sa.String, unique=True),
    sa.Column("token", sa.String, unique=True),
    sa.Column("client", sa.String, nullable=False, index=True),
    sa.Column("name", sa.String, nullable=False),
    sa.Column("registration", sa.String, nullable=False),
    sa.Column("scopes", sa.JSON, nullable=False),
    sa.Column("owner", sa.String, index=True),
    sa.Column("state", sa.String, nullable=False),
    sa.Column("pair_until", sa.Integer, nullable=False),
    sa.Column("next_poll", sa.Integer, nullable=False),
    sa.Column("approved", sa.Integer),
    sa.Column("expires", sa.Integer),
)


class PluginGrant(BaseModel):
    owner: str
    client_id: str
    id: str
    scopes: tuple[PluginScope, ...]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PairingRequest(Input):
    client_id: ClientId
    client_secret: Annotated[str, Field(min_length=32, max_length=256, pattern=r"^[!-~]+$")]
    scopes: Annotated[list[PluginScope], Field(min_length=1, max_length=3)]


class Pairing(BaseModel):
    device_code: str
    user_code: str
    verification_uri: str = "/#/settings/plugins"
    expires_in: int = PAIRING_SECONDS
    interval: int = POLL_INTERVAL


class UserCode(Input):
    user_code: Annotated[str, Field(min_length=1, max_length=20, pattern=r"^[a-zA-Z0-9 -]+$")]


class Decision(UserCode):
    approve: StrictBool


class Exchange(Input):
    device_code: Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$")]


class Token(BaseModel):
    grant_id: str
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    scopes: list[PluginScope]
    expires_in: int


class ConsentView(BaseModel):
    client_id: str
    name: str
    scopes: list[PluginScope]


class GrantView(ConsentView):
    id: str
    created_at: datetime
    expires_at: datetime


class Plugins:
    def __init__(
        self, store: AccountStore, clients: dict[str, PluginClient], throttle: Throttle
    ) -> None:
        self.store = store
        self.clients = clients
        self.throttle = throttle

    def current(self, row: sa.RowMapping) -> bool:
        # A removed permission or a changed client identity takes effect at the next request.
        client = self.clients.get(row["client"])
        return (
            client is not None
            and row["name"] == client.name
            and row["registration"] == client.secret_sha256
            and client.scopes.issuperset(row["scopes"])
        )

    @contextmanager
    def attempt(self, keys: list[str]) -> Iterator[None]:
        try:
            self.throttle.begin(keys)
        except HeldBack as held:
            raise HTTPException(
                429, "slow_down", headers={"Retry-After": str(held.seconds)}
            ) from held
        failed = False
        try:
            yield
        except HTTPException:
            failed = True
            raise
        finally:
            self.throttle.end(keys, failed)

    def start(self, asked: PairingRequest, address: str) -> Pairing:
        with self.attempt(["plugin-client:" + address]):
            client = self.clients.get(asked.client_id)
            if client is None or not secrets.compare_digest(
                client.secret_sha256, token_digest(asked.client_secret)
            ):
                raise HTTPException(401, "invalid_client")
            if not client.scopes.issuperset(asked.scopes):
                raise HTTPException(403, "invalid_scope")
        with self.store.write_transaction() as db:
            now = int(time())
            db.execute(
                table.delete().where(
                    sa.or_(
                        (table.c.state != Consent.CLAIMED) & (table.c.pair_until <= now),
                        table.c.expires <= now,
                    )
                )
            )
            pending = db.scalar(
                sa.select(sa.func.count())
                .select_from(table)
                .where(table.c.client == asked.client_id, table.c.state != Consent.CLAIMED)
            )
            if pending is not None and pending >= MAX_PENDING_PER_CLIENT:
                raise HTTPException(429, "too_many_pairings", headers={"Retry-After": "60"})
            # The short code is typed by the reader. The independent 256-bit device code stays
            # with the connector. Neither credential is kept in the account database.
            while True:
                letters = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
                code = letters[:4] + "-" + letters[4:]
                hashed = code_digest(code)
                if db.scalar(sa.select(table.c.id).where(table.c.code == hashed)) is None:
                    break
            device = new_token()
            db.execute(
                table.insert().values(
                    id=secrets.token_hex(16),
                    device=token_digest(device),
                    code=hashed,
                    client=asked.client_id,
                    name=client.name,
                    registration=client.secret_sha256,
                    scopes=sorted(set(asked.scopes)),
                    state=Consent.PENDING,
                    pair_until=now + PAIRING_SECONDS,
                    next_poll=now,
                )
            )
        return Pairing(device_code=device, user_code=code)

    def review(self, code: str, owner: str, address: str, approve: bool | None) -> ConsentView:
        with (
            self.attempt(["plugin-code-owner:" + owner, "plugin-code-address:" + address]),
            self.store.write_transaction() as db,
        ):
            now = int(time())
            row = (
                db.execute(
                    sa.select(table).where(
                        table.c.code == code_digest(code),
                        table.c.pair_until > now,
                        table.c.state == Consent.PENDING,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None or not self.current(row) or row["owner"] not in (None, owner):
                raise HTTPException(404, "unknown_code")
            change = table.update().where(table.c.id == row["id"]).values(owner=owner)
            if approve is not None:
                # Only the account that saw the permissions can decide, once.
                if row["owner"] != owner:
                    raise HTTPException(404, "unknown_code")
                change = change.values(
                    state=Consent.APPROVED if approve else Consent.DENIED,
                    code=None,
                    approved=now,
                    expires=now + TOKEN_SECONDS,
                )
            db.execute(change)
            return ConsentView(client_id=row["client"], name=row["name"], scopes=row["scopes"])

    def exchange(self, device: str, address: str) -> Token:
        with self.attempt(["plugin-device:" + address]), self.store.write_transaction() as db:
            now = int(time())
            row = (
                db.execute(
                    sa.select(table).where(
                        table.c.device == token_digest(device),
                        table.c.pair_until > now,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None or not self.current(row):
                raise HTTPException(400, "invalid_grant")
            if row["next_poll"] > now:
                delay = str(row["next_poll"] - now)
                raise HTTPException(429, "slow_down", headers={"Retry-After": delay})
            change = table.update().where(table.c.id == row["id"])
            if row["state"] == Consent.APPROVED:
                token = "inf_plugin_" + new_token()
                db.execute(
                    change.values(state=Consent.CLAIMED, device=None, token=token_digest(token))
                )
                return Token(
                    grant_id=row["id"],
                    access_token=token,
                    scopes=row["scopes"],
                    expires_in=row["expires"] - now,
                )
            if row["state"] == Consent.DENIED:
                db.execute(change.values(device=None))
                detail = "access_denied"
            else:
                db.execute(change.values(next_poll=now + POLL_INTERVAL))
                detail = "authorization_pending"
        # A pending poll commits its next permitted time even though its HTTP response is 400.
        raise HTTPException(400, detail)

    def grants(self, owner: str) -> list[GrantView]:
        now = int(time())
        with self.store.transaction() as db:
            rows = db.execute(
                sa.select(table)
                .where(
                    table.c.owner == owner,
                    table.c.expires > now,
                    (table.c.state == Consent.CLAIMED)
                    | ((table.c.state == Consent.APPROVED) & (table.c.pair_until > now)),
                )
                .order_by(table.c.approved.desc(), table.c.id)
            ).mappings()
            return [
                GrantView(
                    id=row["id"],
                    client_id=row["client"],
                    name=row["name"],
                    scopes=row["scopes"],
                    created_at=datetime.fromtimestamp(row["approved"], UTC),
                    expires_at=datetime.fromtimestamp(row["expires"], UTC),
                )
                for row in rows
            ]

    def revoke(self, owner: str, grant_id: str) -> None:
        with self.store.write_transaction() as db:
            removed = db.execute(
                table.delete().where(
                    table.c.id == grant_id,
                    table.c.owner == owner,
                    table.c.state.in_([Consent.APPROVED, Consent.CLAIMED]),
                )
            )
            if not removed.rowcount:
                raise HTTPException(404, "unknown_grant")

    def authenticate(self, token: str, scope: str) -> PluginGrant:
        with self.store.transaction() as db:
            row = (
                db.execute(
                    sa.select(table).where(
                        table.c.token == token_digest(token),
                        table.c.expires > int(time()),
                        table.c.state == Consent.CLAIMED,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None or not self.current(row):
                raise HTTPException(401, "invalid_token", headers={"WWW-Authenticate": "Bearer"})
            if scope not in row["scopes"]:
                raise HTTPException(403, "insufficient_scope")
            return PluginGrant(
                id=row["id"], owner=row["owner"], client_id=row["client"], scopes=row["scopes"]
            )


def plugin_service(request: Request) -> Plugins:
    # The application's provider checks account mode before opening any account tables.
    service: Plugins = request.app.state.plugin_service()
    return service


Service = Annotated[Plugins, Depends(plugin_service)]
Bearer = Annotated[
    HTTPAuthorizationCredentials | None,
    Depends(HTTPBearer(auto_error=False, scheme_name="PluginBearer")),
]


def authenticated_grant(request: Request, scope: str) -> PluginGrant:
    # The gate and the endpoint both require a grant. A request reads the grant only once,
    # including when the endpoint asks for another scope.
    grant: PluginGrant | None = getattr(request.state, "plugin_grant", None)
    if grant is None:
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if (
            len(request.headers.getlist("Authorization")) != 1
            or scheme.lower() != "bearer"
            or not token.startswith("inf_plugin_")
            or len(token) != len("inf_plugin_") + 43
            or not token.isascii()
        ):
            raise HTTPException(401, "invalid_token", headers={"WWW-Authenticate": "Bearer"})
        grant = plugin_service(request).authenticate(token, scope)
        request.state.plugin_grant = grant
    if scope not in grant.scopes:
        raise HTTPException(403, "insufficient_scope")
    return grant


def plugin_access(scope: str) -> Callable[..., PluginGrant]:
    def require(request: Request, credentials: Bearer) -> PluginGrant:
        if credentials is None:
            raise HTTPException(401, "invalid_token", headers={"WWW-Authenticate": "Bearer"})
        return authenticated_grant(request, scope)

    return require


def address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def reader(request: Request) -> str:
    # Only the session gate can supply this value.
    owner: str | None = request.state.owner
    if owner is None:
        raise HTTPException(401, "reader_session_required")
    return owner


Reader = Annotated[str, Depends(reader)]
pairing = APIRouter(tags=["connector pairing"])
management = APIRouter()


@pairing.post(
    PAIRINGS,
    responses={
        401: {"description": "Unknown client or incorrect client secret."},
        403: {"description": "The client cannot request these scopes or accounts are disabled."},
        429: {
            "description": "Too many attempts or pending pairings. Observe Retry-After in seconds."
        },
    },
)
def start_pairing(asked: PairingRequest, request: Request, service: Service) -> Pairing:
    return service.start(asked, address(request))


@pairing.post(
    TOKEN,
    responses={
        400: {"description": "detail is authorization_pending, access_denied or invalid_grant."},
        403: {"description": "Accounts are disabled."},
        429: {"description": "Wait at least Retry-After seconds before polling again."},
    },
)
def exchange_device_code(asked: Exchange, request: Request, service: Service) -> Token:
    return service.exchange(asked.device_code, address(request))


@management.post(MANAGE + "/preview")
def preview_plugin(
    asked: UserCode, request: Request, owner: Reader, service: Service
) -> ConsentView:
    return service.review(asked.user_code, owner, address(request), None)


@management.post(MANAGE + "/decision", status_code=HTTPStatus.NO_CONTENT)
def decide_plugin(asked: Decision, request: Request, owner: Reader, service: Service) -> None:
    service.review(asked.user_code, owner, address(request), asked.approve)


@management.get(MANAGE + "/grants")
def plugin_grants(owner: Reader, service: Service, response: Response) -> list[GrantView]:
    response.headers["Cache-Control"] = "no-store"
    return service.grants(owner)


@management.delete(MANAGE + "/grants/{grant_id}", status_code=HTTPStatus.NO_CONTENT)
def revoke_plugin(grant_id: str, owner: Reader, service: Service) -> None:
    service.revoke(owner, grant_id)
