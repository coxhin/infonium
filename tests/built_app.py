import os
import shutil
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from infonium import api

# The app in a browser, as it is served: built by the bundler the app is built with, and served
# with the service under its prefix as one origin, on a port of the loopback a test names.
WEB = Path(__file__).parent.parent / "web"
LOOPBACK = "127.0.0.1"
START_SECONDS = 10.0
POLL_SECONDS = 0.01


# The setting of the host that serves kept pages apart, which the bundler writes into the app's
# policy (vite.config.ts), from the environment before the repository's .env file.
PAGE_ORIGIN_SETTING = "INFONIUM_PAGE_ORIGIN"


def built_into(folder: Path, port: int, page_origin: str = "") -> Path:
    # The app as `vite build` makes it; the bundler is told the port it would ask the service on,
    # and the page host's origin, none by default, whatever the repository's .env file says. A
    # build that fails fails the test with what vite said.
    node = shutil.which("node")
    vite = WEB / "node_modules" / "vite" / "bin" / "vite.js"
    if node is None or not vite.exists():
        pytest.skip("node or the app's own packages not found: run make install")
    built = subprocess.run(
        [node, str(vite), "build", "--outDir", str(folder), "--emptyOutDir", "--logLevel", "warn"],
        cwd=WEB,
        env={**os.environ, "API_PORT": str(port), PAGE_ORIGIN_SETTING: page_origin},
        capture_output=True,
        text=True,
    )
    if built.returncode != 0:
        pytest.fail(
            f"vite build ended with {built.returncode}:\n{built.stdout}{built.stderr}",
            pytrace=False,
        )
    return folder


def app_and_service(built: Path) -> ASGIApp:
    # The service under its prefix, and the app's files beside it, as one origin.
    files = StaticFiles(directory=built, html=True)

    async def served(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(api.API_PREFIX):
            await api.app(scope, receive, send)
        else:
            await files(scope, receive, send)

    return served


@contextmanager
def listening(served: ASGIApp, port: int) -> Iterator[str]:
    # Served by uvicorn in this process on the loopback, beside the test's client of the same
    # service, which started it.
    config = uvicorn.Config(served, host=LOOPBACK, port=port, lifespan="off", log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + START_SECONDS
    while not server.started:
        if not thread.is_alive() or time.monotonic() > deadline:
            raise RuntimeError(f"uvicorn did not start on port {port}")
        time.sleep(POLL_SECONDS)
    try:
        yield f"http://{LOOPBACK}:{port}"
    finally:
        server.should_exit = True
        thread.join()
