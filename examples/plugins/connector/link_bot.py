"""Pair a console reader and submit a link. Run with Python 3 and httpx installed."""

import argparse
import os
import sys
import time
from urllib.parse import urlsplit

import httpx


def public_origin(value: str) -> str:
    parsed = urlsplit(value)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or not (parsed.scheme == "https" or (local and parsed.scheme == "http"))
    ):
        raise ValueError("Use the public HTTPS origin of infonium, or HTTP on loopback.")
    return value.rstrip("/")


def browser_address(origin: str, path: str) -> str:
    if not path.startswith("/#/"):
        raise ValueError("Expected a reader link relative to the configured origin.")
    return origin + path


def pair(client: httpx.Client, origin: str, scopes: list[str]) -> str:
    answer = client.post(
        "/api/plugins/v1/pairings",
        json={
            "client_id": os.environ["BOT_CLIENT_ID"],
            "client_secret": os.environ["BOT_CLIENT_SECRET"],
            "scopes": scopes,
        },
    )
    answer.raise_for_status()
    pairing = answer.json()
    # A chat adapter sends only these two values to the reader who started the pairing.
    print(browser_address(origin, pairing["verification_uri"]), pairing["user_code"], flush=True)
    deadline = time.monotonic() + pairing["expires_in"]
    delay = pairing["interval"]
    while time.monotonic() + delay < deadline:
        time.sleep(delay)
        answer = client.post("/api/plugins/v1/token", json={"device_code": pairing["device_code"]})
        if answer.status_code == 429:
            delay = max(pairing["interval"], int(answer.headers["Retry-After"]))
        elif answer.status_code == 400:
            detail = answer.json()["detail"]
            if detail == "access_denied":
                raise ValueError("The reader declined this connection.")
            if detail == "invalid_grant":
                raise ValueError("This pairing is no longer valid. Start a new pairing.")
            if detail != "authorization_pending":
                answer.raise_for_status()
            delay = pairing["interval"]
        else:
            answer.raise_for_status()
            token = answer.json()
            print(f"Connection ID: {token['grant_id']}", file=sys.stderr)
            return str(token["access_token"])
    raise ValueError("The pairing code expired.")


def submit(client: httpx.Client, origin: str, url: str, digest: bool) -> None:
    answer = client.post("/api/plugins/v1/items", json={"url": url})
    answer.raise_for_status()
    item = answer.json()
    print(browser_address(origin, item["reader_url"]), flush=True)
    if not digest:
        return
    resource = f"/api/plugins/v1/items/{item['id']}"
    deadline = time.monotonic() + 120
    while item["status"] == "pending" and time.monotonic() < deadline:
        time.sleep(2)
        answer = client.get(resource)
        answer.raise_for_status()
        item = answer.json()
    if item["status"] != "ready":
        raise ValueError("See the reading status at the reader link.")
    answer = client.post(resource + "/digest")
    if answer.status_code == 429:
        raise ValueError(
            f"The next digest attempt can be made in {answer.headers['Retry-After']}s."
        )
    answer.raise_for_status()
    for section in answer.json()["sections"]:
        print(section["title"])
        for statement in section["statements"]:
            print(statement["text"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="source to read")
    parser.add_argument("--digest", action="store_true", help="request and print a cited overview")
    args = parser.parse_args()
    origin = public_origin(os.environ["INFONIUM_ORIGIN"])
    scopes = ["items:submit"]
    if args.digest:
        scopes.extend(["items:read", "digests:write"])
    with httpx.Client(base_url=origin, follow_redirects=False, timeout=120) as client:
        token = pair(client, origin, scopes)
        client.headers["Authorization"] = "Bearer " + token
        submit(client, origin, args.url, args.digest)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, httpx.HTTPError) as error:
        sys.exit(str(error))
