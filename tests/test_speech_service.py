import select
import shutil
import socket
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread, Timer

import httpx2
import pytest
from filelock import FileLock
from openai import OpenAI
from pydantic import SecretStr

from infonium import speech
from infonium.document import UnreadableSource
from infonium.recording import AudioTrack
from infonium.speech_service import SpeechListener, SpeechService, held_speech

CONTAINER_RUNNER = Path(__file__).resolve().parents[1] / "engines" / "speech" / "run-on-demand"


@contextmanager
def listening(service: SpeechService, *, shutdown_seconds: float = 1) -> Iterator[Path]:
    # Unix socket paths have a short length limit even when the checkout is deep.
    with TemporaryDirectory(prefix="infonium-speech-") as folder:
        path = Path(folder) / "listen.sock"
        with SpeechListener(path, service, shutdown_seconds=shutdown_seconds) as listener:
            thread = Thread(target=partial(listener.serve_forever, poll_interval=0.01))
            thread.start()
            try:
                yield path
            finally:
                listener.shutdown()
                thread.join()


def test_a_recogniser_is_started_and_stopped_for_overlapping_recordings() -> None:
    calls: list[str] = []
    stopped = Event()

    def stop() -> None:
        calls.append("stop")
        stopped.set()

    service = SpeechService(partial(calls.append, "start"), stop, idle_seconds=0)
    with listening(service) as path:
        assert calls == []
        with held_speech(path):
            assert calls == ["start"]
            with held_speech(path):
                assert calls == ["start"]
            service.stop_if_idle()
            assert calls == ["start"]
        assert stopped.wait(2)
        assert calls == ["start", "stop"]


def test_a_failed_start_releases_the_partly_started_container_and_can_be_retried() -> None:
    calls: list[str] = []
    stopped = Event()

    def start() -> None:
        calls.append("start")
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, "docker")

    def stop() -> None:
        calls.append("stop")
        stopped.set()

    with listening(SpeechService(start, stop, idle_seconds=0)) as path:
        with pytest.raises(UnreadableSource, match="local speech recogniser"), held_speech(path):
            pytest.fail("the recogniser did not start")
        assert stopped.wait(2)
        assert calls == ["start", "stop"]
        stopped.clear()
        with held_speech(path):
            assert calls == ["start", "stop", "start"]
        assert stopped.wait(2)
        assert calls == ["start", "stop", "start", "stop"]


@pytest.mark.skipif(shutil.which("flock") is None, reason="flock is installed in the speech image")
def test_the_recogniser_stops_when_the_supervisor_loses_its_lock(tmp_path: Path) -> None:
    path = tmp_path / "supervisor.lock"
    with FileLock(path) as supervisor:
        process = subprocess.Popen(
            [
                "bash",
                str(CONTAINER_RUNNER),
                str(path),
                sys.executable,
                "-u",
                "-c",
                "import time; print('listening'); time.sleep(60)",
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            assert process.stdout is not None
            assert select.select([process.stdout], [], [], 5)[0], "the recogniser did not start"
            assert process.stdout.readline().strip() == "listening"
            assert process.poll() is None
            supervisor.release()
            assert process.wait(timeout=5) == 0
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
            if process.stdout is not None:
                process.stdout.close()


def test_a_client_cannot_keep_the_listener_open_past_its_shutdown_grace() -> None:
    service = SpeechService(lambda: None, lambda: None, idle_seconds=0)
    timed_out = Event()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(2)

        def disconnect() -> None:
            timed_out.set()
            connection.shutdown(socket.SHUT_RDWR)

        watchdog = Timer(3, disconnect)
        try:
            with listening(service, shutdown_seconds=0) as path:
                connection.connect(str(path))
                connection.sendall(b"L")
                assert connection.recv(1) == b"1"
                watchdog.start()
            assert not timed_out.is_set()
            assert connection.recv(1) == b""
        finally:
            watchdog.cancel()


def test_a_lease_still_starting_when_the_listener_closes_is_refused() -> None:
    starting = Event()

    def start() -> None:
        starting.set()
        assert service.closing.wait(3)

    service = SpeechService(start, lambda: None, idle_seconds=60)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(3)
        with listening(service) as path:
            connection.connect(str(path))
            connection.sendall(b"L")
            assert starting.wait(2)
        assert connection.recv(1) == b""


def test_sigterm_while_an_accepted_connection_is_handed_to_a_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docker = tmp_path / "docker"
    docker.write_text('#!/bin/sh\necho "$*" >> "${INFONIUM_SPEECH_LOCK_FILE}.calls"\n')
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    # Deliver the real signal after socketserver has recorded the thread it will join.
    supervisor = """
import signal
from threading import Thread
from infonium.speech_service import main

start = Thread.start
def interrupt_then_start(thread):
    signal.raise_signal(signal.SIGTERM)
    start(thread)
Thread.start = interrupt_then_start
main()
"""
    with TemporaryDirectory(prefix="infonium-speech-") as folder:
        path = Path(folder) / "listen.sock"
        command = [sys.executable, "-c", supervisor, "--socket", str(path)]
        with subprocess.Popen(command, stderr=subprocess.PIPE, text=True) as process:
            try:
                assert process.stderr is not None
                assert select.select([process.stderr], [], [], 5)[0]
                assert "listening on" in process.stderr.readline()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.connect(str(path))
                    assert process.wait(5) == 0, process.stderr.read()
                assert not path.exists()
                calls = Path(f"{path}.lock.calls").read_text().splitlines()
                assert len(calls) == 2
                assert all(line.endswith("stop --timeout 10 recogniser") for line in calls)
            finally:
                process.kill()


def test_all_the_pieces_of_one_recording_share_one_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    stopped = Event()
    service = SpeechService(partial(calls.append, "start"), stopped.set, idle_seconds=0)
    sliver = b"\0" * speech.SLIVER_BYTES
    monkeypatch.setattr(speech, "decoded", lambda audio: (sliver for _ in range(200)))

    def answer(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/v1/audio/transcriptions"
        service.stop_if_idle()
        assert not stopped.is_set()
        calls.append("piece")
        segment = {"text": "a word", "start": 0, "end": 1, "no_speech_prob": 0, "avg_logprob": 0}
        return httpx2.Response(200, json={"segments": [segment]})

    def client(**options: object) -> OpenAI:
        return OpenAI(
            base_url="http://127.0.0.1:8750/v1",
            api_key="unused",
            http_client=httpx2.Client(transport=httpx2.MockTransport(answer)),
        )

    monkeypatch.setattr(speech, "OpenAI", client)
    audio = AudioTrack(file=tmp_path / "voice.wav", media_type="audio/wav")
    with listening(service) as path:
        recogniser = speech.Recogniser(
            base_url="http://127.0.0.1:8750/v1",
            api_key=SecretStr("unused"),
            model="whisper",
            socket=path,
        )
        transcript = speech.transcribe(audio, recogniser, [])
        assert calls == ["start", "piece", "piece"]
        assert len(transcript.utterances) == 2
        assert stopped.wait(2)
