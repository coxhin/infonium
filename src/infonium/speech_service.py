"""Hold the local speech container while recordings are being transcribed."""

import argparse
import errno
import logging
import math
import os
import re
import signal
import socket
import socketserver
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from hashlib import sha256
from pathlib import Path
from threading import Condition, Event, Lock
from types import FrameType

from filelock import FileLock

from infonium import lineage
from infonium.document import UnreadableSource

logger = logging.getLogger(__name__)

LEASE = b"L"
READY = b"1"
HANDSHAKE_SECONDS = 2.0
START_SECONDS = 180
STOP_SECONDS = 30
SHUTDOWN_SECONDS = 10.0
LEASE_SECONDS = START_SECONDS + STOP_SECONDS + HANDSHAKE_SECONDS
IDLE_SECONDS = 60.0
DOWNLOAD_SECONDS = 1800
UNAVAILABLE = "the local speech recogniser could not start"
DOCKER_SETTINGS = re.compile(
    r"PATH|HOME|XDG_CONFIG_HOME|XDG_RUNTIME_DIR|DOCKER_CONFIG|DOCKER_CONTEXT|DOCKER_HOST|"
    r"SPEECH_GPU|SPEECH_PORT|HF_HUB_DISABLE_XET"
)
DOWNLOAD_MODEL = """\
import signal
import sys
from huggingface_hub import snapshot_download

signal.alarm(int(sys.argv[2]))
snapshot_download(sys.argv[1], token=False)
"""


@contextmanager
def held_speech(path: Path | None) -> Iterator[None]:
    if path is None:
        yield
        return
    # The connection stands for one recording, even across pauses between HTTP requests.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(LEASE_SECONDS)
        try:
            connection.connect(str(path))
            connection.sendall(LEASE)
            if connection.recv(1) != READY:
                raise UnreadableSource(UNAVAILABLE)
        except OSError as failure:
            raise UnreadableSource(f"{UNAVAILABLE}: {failure}", UNAVAILABLE) from failure
        yield


class SpeechService:
    def __init__(
        self,
        start: Callable[[], None],
        stop: Callable[[], None],
        idle_seconds: float,
        *,
        closing: Event | None = None,
    ) -> None:
        self.start = start
        self.stop = stop
        self.idle_seconds = idle_seconds
        self.lock = Lock()
        self.closing = closing if closing is not None else Event()
        self.leases = 0
        self.stop_at: float | None = None

    @contextmanager
    def hold(self) -> Iterator[None]:
        with self.lock:
            if self.closing.is_set():
                raise ConnectionAbortedError
            if not self.leases:
                # Even a failed start may have left a container running.
                self.stop_at = time.monotonic()
                self.start()
                # Shutdown gives time to existing recordings. A waiting client has not begun one.
                if self.closing.is_set():
                    raise ConnectionAbortedError
            self.leases += 1
            self.stop_at = None
        try:
            yield
        finally:
            with self.lock:
                self.leases -= 1
                if not self.leases:
                    self.stop_at = time.monotonic() + self.idle_seconds

    def stop_if_idle(self) -> None:
        # The listener must be able to accept leases while a handler starts the container.
        if not self.lock.acquire(blocking=False):
            return
        try:
            if self.stop_at is None or time.monotonic() < self.stop_at:
                return
            try:
                self.stop()
            except (OSError, subprocess.SubprocessError):
                logger.exception("Could not stop the idle speech recogniser")
                self.stop_at = time.monotonic() + max(self.idle_seconds, 1)
            else:
                self.stop_at = None
        finally:
            self.lock.release()


class SpeechRequest(socketserver.BaseRequestHandler):
    request: socket.socket
    server: "SpeechListener"

    def handle(self) -> None:
        with self.server.drained:
            if self.server.speech.closing.is_set():
                return
            self.server.connections.add(self.request)
        try:
            self.request.settimeout(HANDSHAKE_SECONDS)
            if self.request.recv(1) != LEASE:
                return
            self.request.settimeout(None)
            with self.server.speech.hold():
                self.request.sendall(READY)
                self.request.recv(1)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, TimeoutError):
            return
        except (OSError, subprocess.SubprocessError):
            logger.exception("Could not hold the speech recogniser")
        finally:
            with self.server.drained:
                self.server.connections.remove(self.request)
                self.server.drained.notify_all()


class SpeechListener(socketserver.ThreadingUnixStreamServer):
    def __init__(
        self, path: Path, speech: SpeechService, *, shutdown_seconds: float = SHUTDOWN_SECONDS
    ) -> None:
        self.speech = speech
        self.shutdown_seconds = shutdown_seconds
        self.drained = Condition()
        self.connections: set[socket.socket] = set()
        super().__init__(str(path), SpeechRequest)

    def service_actions(self) -> None:
        self.speech.stop_if_idle()

    def server_close(self) -> None:
        self.speech.closing.set()
        self.socket.close()
        # Let recordings finish before waking any handlers whose clients are still connected.
        with self.drained:
            if not self.drained.wait_for(lambda: not self.connections, self.shutdown_seconds):
                for connection in self.connections:
                    with suppress(OSError):
                        connection.shutdown(socket.SHUT_RDWR)
        super().server_close()


def clear_stale_socket(path: Path) -> None:
    if path.is_symlink():
        raise FileExistsError(f"refusing to remove symbolic link {path}")
    if not path.exists():
        return
    if not path.is_socket():
        raise FileExistsError(f"{path} is not a Unix socket")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(HANDSHAKE_SECONDS)
        try:
            probe.connect(str(path))
        except OSError as failure:
            if failure.errno != errno.ECONNREFUSED:
                raise
        else:
            raise FileExistsError(f"another service is listening at {path}")
    path.unlink()


def run_speech_service(
    path: Path,
    idle_seconds: float,
    download_model: str | None = None,
    *,
    closing: Event | None = None,
) -> None:
    path = path.parent.resolve() / path.name
    lock_path = f"{path}.lock"
    compose = Path("engines/speech/compose.yaml").resolve()
    override = compose.with_name("compose.on-demand.yaml")
    # A different control socket owns a different Compose project, even if its port clashes.
    project = "infonium-speech-" + sha256(os.fsencode(path)).hexdigest()[:16]
    command = [
        "docker",
        "compose",
        "--env-file",
        os.devnull,
        "-p",
        project,
        "-f",
        str(compose),
        "-f",
        str(override),
    ]

    def run_docker(args: list[str], timeout: int) -> None:
        with lineage.started(
            args,
            DOCKER_SETTINGS,
            {"INFONIUM_SPEECH_LOCK_FILE": lock_path},
            stdin=subprocess.DEVNULL,
            stdout=None,
            stderr=None,
        ) as process:
            if status := process.wait(timeout=timeout):
                raise subprocess.CalledProcessError(status, args)

    def start() -> None:
        run_docker(
            [*command, "up", "-d", "--wait", "--wait-timeout", "60", "recogniser"], START_SECONDS
        )

    def stop() -> None:
        run_docker([*command, "stop", "--timeout", "10", "recogniser"], STOP_SECONDS)

    # The container can detect the loss of this kernel lock even if the supervisor is killed.
    with FileLock(lock_path, mode=0o644, timeout=0):
        clear_stale_socket(path)
        # A previous supervisor at this socket may have been killed while a container ran.
        stop()
        if download_model is not None:
            run_docker(["docker", "volume", "create", "infonium-speech_models"], STOP_SECONDS)
            run_docker(
                [
                    *command,
                    "run",
                    "--rm",
                    "--no-deps",
                    "-T",
                    "-e",
                    "NVIDIA_VISIBLE_DEVICES=void",
                    "--entrypoint",
                    "python",
                    "recogniser",
                    "-c",
                    DOWNLOAD_MODEL,
                    download_model,
                    str(DOWNLOAD_SECONDS),
                ],
                DOWNLOAD_SECONDS + STOP_SECONDS,
            )
            return
        speech = SpeechService(start, stop, idle_seconds, closing=closing)
        umask = os.umask(0o117)
        try:
            server = SpeechListener(path, speech)
        finally:
            os.umask(umask)
        try:
            with server:
                logger.info("Speech service listening on %s", path)
                server.timeout = 0.5
                while not speech.closing.is_set():
                    server.handle_request()
                    if not speech.closing.is_set():
                        speech.stop_if_idle()
        finally:
            try:
                stop()
            finally:
                path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--idle-seconds", type=float, default=IDLE_SECONDS)
    parser.add_argument("--download-model", help="Download the named model to disk and exit.")
    args = parser.parse_args()
    if not math.isfinite(args.idle_seconds) or args.idle_seconds < 0:
        parser.error("--idle-seconds must be finite and at least zero")
    logging.basicConfig(level=logging.INFO)
    closing = Event()
    stopping = False

    def interrupted(signum: int, frame: FrameType | None) -> None:
        nonlocal stopping
        # A repeated signal must not interrupt the closing of held leases.
        if not stopping:
            stopping = True
            if args.download_model is not None:
                raise KeyboardInterrupt
            # Let the listener finish handing its accepted socket to the request thread.
            closing.set()

    signal.signal(signal.SIGINT, interrupted)
    signal.signal(signal.SIGTERM, interrupted)
    with suppress(KeyboardInterrupt):
        run_speech_service(args.socket, args.idle_seconds, args.download_model, closing=closing)
