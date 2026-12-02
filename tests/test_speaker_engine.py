import json
import logging
import signal
import sys
from collections.abc import Callable
from enum import StrEnum
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from infonium.document import UnreadableSource
from infonium.speakers import engine
from infonium.speakers.turns import VoiceTurn
from tests.speaker_engine_standin import (
    CAN_RUN,
    NO_VOICES,
    decoder,
    engine_in,
    heard,
    report_of,
    told,
)
from tests.voices import reports

# The judgments of E1 and E2: whether the engine that hears who speaks when in a recording is
# installed, and what becomes of a recording where it fails.
STARTS = settings(max_examples=12, suppress_health_check=[HealthCheck.function_scoped_fixture])
# The limits that tests lower, and how long a stand-in goes on that outlasts them.
LOWERED_SECONDS = 0.5
OUTLASTING_SECONDS = 60
# No recording is longer than this many seconds.
YEAR = 366 * 24 * 60 * 60
# Signals that end a shell that sends them to itself, wherever the tests are started from.
DEADLY_SIGNALS = (signal.SIGTERM, signal.SIGKILL, signal.SIGUSR1, signal.SIGUSR2, signal.SIGALRM)


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.INFO, logger="infonium")
    return caplog


def warnings(log: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in log.records
        if record.name.startswith("infonium") and record.levelno >= logging.WARNING
    ]


# E1: an engine is installed where it can be started without a file and ends with status 0.


class Uninstalled(StrEnum):
    MISSING = "no file"
    FOLDER = "a folder"
    UNEXECUTABLE = "a file that may not be run"
    UNINTERPRETED = "a program whose interpreter is missing"
    NO_PROGRAM = "a file that is no program"
    FAILING = "a program that ends with a failing status"
    ENDLESS = "a program that does not end"


def uninstalled_engine(folder: Path, kind: Uninstalled) -> Path:
    # An engine that would report a voice if it were given a file, but is not installed.
    report = told(report_of([VoiceTurn(speaker="speaker_0", start=0, end=60)]))
    match kind:
        case Uninstalled.MISSING:
            return folder / "no-such-engine"
        case Uninstalled.FOLDER:
            return folder
        case Uninstalled.UNEXECUTABLE:
            program = engine_in(folder, report)
            program.chmod(0o644)
            return program
        case Uninstalled.UNINTERPRETED:
            return engine_in(folder, report, str(folder / "no-such-interpreter"))
        case Uninstalled.NO_PROGRAM:
            program = engine_in(folder, report)
            program.write_text("no program of any kind")
            return program
        case Uninstalled.FAILING:
            return engine_in(folder, f"[ $# -gt 0 ] || exit 3\n{report}")
        case Uninstalled.ENDLESS:
            return engine_in(folder, f"[ $# -gt 0 ] || exec sleep {OUTLASTING_SECONDS}\n{report}")


@pytest.fixture
def uninstalled(
    tmp_path: Path, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Path:
    monkeypatch.setattr(engine, "READY_LIMIT_SECONDS", LOWERED_SECONDS)
    return uninstalled_engine(tmp_path, request.param)


each_uninstalled = pytest.mark.parametrize("uninstalled", list(Uninstalled), indirect=True)


@given(written=st.sampled_from(["", "ready", NO_VOICES]), channel=st.sampled_from(["1", "2"]))
@STARTS
def test_an_engine_that_started_without_a_file_ends_with_status_0_is_installed(
    written: str, channel: str
) -> None:
    with TemporaryDirectory() as folder:
        program = engine_in(Path(folder), f"[ $# -eq 0 ] || exit 1\necho '{written}' >&{channel}")
        assert engine.is_installed(program), (
            "E1: an engine that can be started without a file and ends with status 0 is taken for "
            "one that is not installed"
        )


@given(status=st.integers(1, 255))
@STARTS
def test_an_engine_that_ends_with_another_status_is_not_installed(status: int) -> None:
    with TemporaryDirectory() as folder:
        program = engine_in(Path(folder), f"[ $# -gt 0 ] || exit {status}\n{told(NO_VOICES)}")
        assert not engine.is_installed(program), (
            f"E1: an engine that, started without a file, ends with status {status} is taken for "
            "an installed one"
        )


@each_uninstalled
def test_what_cannot_be_started_or_does_not_end_with_status_0_is_not_installed(
    uninstalled: Path,
) -> None:
    assert not engine.is_installed(uninstalled), (
        "E1: what cannot be started without a file, or does not end with status 0, is taken for "
        "an installed engine"
    )


@each_uninstalled
def test_where_the_engine_is_not_installed_nothing_of_the_recording_is_decoded(
    uninstalled: Path,
) -> None:
    started = decoder()
    heard(uninstalled, started)
    assert not started.called, (
        f"E1: ffmpeg is started though the engine is not installed: {started.call_args_list}"
    )


@each_uninstalled
def test_where_the_engine_is_not_installed_there_are_no_turns(uninstalled: Path) -> None:
    turns = heard(uninstalled)
    assert turns == [], f"E1: an engine that is not installed gives turns: {turns}"


@given(report=reports())
@example(report=[VoiceTurn(speaker="speaker_0", start=0, end=YEAR)])
@STARTS
def test_where_the_engine_is_installed_there_are_the_turns_it_reports(
    report: list[VoiceTurn],
) -> None:
    with TemporaryDirectory() as folder:
        turns = heard(engine_in(Path(folder), f"{CAN_RUN}\n{told(report_of(report))}"))
    by_time = sorted(turns, key=lambda turn: (turn.start, turn.end, turn.speaker))
    assert by_time == sorted(report, key=lambda turn: (turn.start, turn.end, turn.speaker)), (
        f"E1: of an installed engine's report {report}, the turns {turns} are given"
    )


def test_an_engine_named_from_the_working_folder_is_heard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    turns = [VoiceTurn(speaker="speaker_0", start=0, end=60)]
    program = engine_in(tmp_path, f"{CAN_RUN}\n{told(report_of(turns))}")
    monkeypatch.chdir(tmp_path.parent)
    assert heard(program.relative_to(tmp_path.parent)) == turns, (
        "E1: an engine that can be started from the working folder by its path there is not heard"
    )


# E2: an engine that fails, or reports what is no report.

# What a program writes on a line of its own: printable, and neither blank nor long.
complaints = st.text(
    st.characters(min_codepoint=0x21, max_codepoint=0x7E, exclude_characters="'\\"),
    min_size=1,
    max_size=40,
)


def failing_engine(folder: str, complained: list[str], status: int) -> Path:
    # An engine that complains, reports a voice all the same, and ends with a failing status.
    report = told(report_of([VoiceTurn(speaker="speaker_0", start=0, end=60)]))
    lines = [f"printf '%s\\n' '{line}' >&2" for line in complained]
    return engine_in(Path(folder), "\n".join([CAN_RUN, *lines, report, f"exit {status}"]))


@given(complained=st.lists(complaints, max_size=3), status=st.integers(1, 255))
@STARTS
def test_an_engine_that_ends_with_a_failing_status_leaves_no_turns(
    complained: list[str], status: int
) -> None:
    with TemporaryDirectory() as folder:
        turns = heard(failing_engine(folder, complained, status))
    assert turns == [], f"E2: an engine that ended with status {status} gives turns: {turns}"


@given(complained=st.lists(complaints, min_size=1, max_size=3), status=st.integers(1, 255))
@STARTS
def test_one_warning_says_what_an_engine_that_failed_wrote_last(
    log: pytest.LogCaptureFixture, complained: list[str], status: int
) -> None:
    log.clear()
    with TemporaryDirectory() as folder:
        heard(failing_engine(folder, complained, status))
    warned = warnings(log)
    assert len(warned) == 1 and complained[-1] in warned[0], (
        f"E2: an engine ended with status {status} after it wrote {complained} on its standard "
        f"error, and the log does not tell the last of it in one warning: {warned}"
    )


# What is no report, by what it is, made of the turns of a report.
IMPOSSIBLE_TURNS: dict[str, Any] = {
    "of a ninth voice": {"speaker": "speaker_8", "start": 0, "end": 1},
    "of a name": {"speaker": "Ann", "start": 0, "end": 1},
    "of nobody": {"speaker": None, "start": 0, "end": 1},
    "of no voice": {"start": 0, "end": 1},
    "without an end": {"speaker": "speaker_0", "start": 0},
    "that ends before it starts": {"speaker": "speaker_0", "start": 2, "end": 1},
    "that ends when it starts": {"speaker": "speaker_0", "start": 1, "end": 1},
    "before the recording": {"speaker": "speaker_0", "start": -1, "end": 1},
    "without end": {"speaker": "speaker_0", "start": 0, "end": float("inf")},
    "at no time": {"speaker": "speaker_0", "start": float("nan"), "end": 1},
    "later than a year": {"speaker": "speaker_0", "start": 0, "end": YEAR + 1},
    "begun after a year": {"speaker": "speaker_0", "start": YEAR + 1, "end": YEAR + 2},
    "that is a word": "speaker_0",
}
NO_REPORTS: dict[str, Callable[[list[Any]], str]] = {
    "nothing": lambda turns: "",
    "words": lambda turns: "bad report",
    "a list": json.dumps,
    "no turns": lambda turns: json.dumps({"voices": turns}),
    "turns that are no list": lambda turns: json.dumps({"turns": dict(enumerate(turns))}),
    "a report cut short": lambda turns: json.dumps({"turns": turns})[:-1],
    "a report and more": lambda turns: f"{json.dumps({'turns': turns})}\ndone",
    **{
        f"a turn {what}": partial(lambda turn, turns: json.dumps({"turns": [*turns, turn]}), turn)
        for what, turn in IMPOSSIBLE_TURNS.items()
    },
}
each_no_report = pytest.mark.parametrize("kind", NO_REPORTS)
FEW_STARTS = settings(STARTS, max_examples=3)


def engine_writing_no_report(folder: str, kind: str, turns: list[VoiceTurn]) -> Path:
    written = NO_REPORTS[kind]([turn.model_dump() for turn in turns])
    return engine_in(Path(folder), f"{CAN_RUN}\n{told(written)}")


@each_no_report
@given(turns=reports())
@FEW_STARTS
def test_an_engine_that_writes_what_is_no_report_leaves_no_turns(
    kind: str, turns: list[VoiceTurn]
) -> None:
    with TemporaryDirectory() as folder:
        found = heard(engine_writing_no_report(folder, kind, turns))
    assert found == [], f"E2: an engine that wrote {kind}, no report, gives turns: {found}"


@each_no_report
@given(turns=reports())
@FEW_STARTS
def test_an_engine_that_writes_what_is_no_report_leaves_one_warning(
    log: pytest.LogCaptureFixture, kind: str, turns: list[VoiceTurn]
) -> None:
    log.clear()
    with TemporaryDirectory() as folder:
        heard(engine_writing_no_report(folder, kind, turns))
    warned = warnings(log)
    assert len(warned) == 1, (
        f"E2: an engine wrote {kind}, no report, and the log holds not one warning: {warned}"
    )


@pytest.fixture
def outlasting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    # An engine that reports a voice, but only long after its limit.
    monkeypatch.setattr(engine, "ENGINE_LIMIT_SECONDS", LOWERED_SECONDS)
    report = told(report_of([VoiceTurn(speaker="speaker_0", start=0, end=60)]))
    return engine_in(tmp_path, f"{CAN_RUN}\nsleep {OUTLASTING_SECONDS}\n{report}")


def test_an_engine_that_outlasts_its_limit_leaves_no_turns(outlasting: Path) -> None:
    turns = heard(outlasting)
    assert turns == [], f"E2: an engine that outlasted its limit gives turns: {turns}"


def test_an_engine_that_outlasts_its_limit_leaves_one_warning(
    outlasting: Path, log: pytest.LogCaptureFixture
) -> None:
    heard(outlasting)
    warned = warnings(log)
    assert len(warned) == 1, (
        f"E2: an engine outlasted its limit, and the log holds not one warning: {warned}"
    )


def stopped_engine(folder: Path, deadly: signal.Signals, asked: bool) -> Path:
    # An engine that a signal stops while it is asked whether it is installed, or while it hears
    # a recording, after it has reported a voice.
    report = told(report_of([VoiceTurn(speaker="speaker_0", start=0, end=60)]))
    stopped = f"{report}\nkill -{deadly.value} $$\nsleep {OUTLASTING_SECONDS}"
    return engine_in(folder, stopped if asked else f"{CAN_RUN}\n{stopped}")


each_deadly_signal = pytest.mark.parametrize("deadly", DEADLY_SIGNALS, ids=lambda one: one.name)


@each_deadly_signal
@pytest.mark.parametrize("asked", [False, True], ids=["while it hears", "while it is asked"])
def test_an_engine_stopped_by_a_signal_fails_the_reading_by_the_signals_name(
    tmp_path: Path, deadly: signal.Signals, asked: bool
) -> None:
    with pytest.raises(UnreadableSource) as raised:
        heard(stopped_engine(tmp_path, deadly, asked))
    assert deadly.name in str(raised.value), (
        f"E2: the reading whose engine {deadly.name} stopped fails without naming it: "
        f"{raised.value}"
    )


@each_deadly_signal
def test_an_engine_stopped_while_it_is_asked_is_not_taken_for_one_that_is_not_installed(
    tmp_path: Path, deadly: signal.Signals
) -> None:
    with pytest.raises(UnreadableSource) as raised:
        engine.is_installed(stopped_engine(tmp_path, deadly, True))
    assert deadly.name in str(raised.value), (
        f"E2: an engine that {deadly.name} stopped while it was asked whether it is installed is "
        f"not told by that name: {raised.value}"
    )


# A program that fails by itself ends so; nothing of it is dumped, which the machine would keep.
CRASHES = ("SIGILL", "SIGTRAP", "SIGABRT", "SIGBUS", "SIGFPE", "SIGSEGV", "SIGSYS")
DUMPABLE = 4
CRASHING = """\
import ctypes, os, signal, sys
if len(sys.argv) > 1 or {asked}:
    ctypes.CDLL(None).prctl({dumpable}, 0)
    os.write(1, {report!r})
    os.kill(os.getpid(), signal.{crash})
"""


def crashing_engine(folder: Path, crash: str, asked: bool) -> Path:
    # An engine that reports a voice and crashes, while it hears a recording or when it is asked.
    report = report_of([VoiceTurn(speaker="speaker_0", start=0, end=60)]).encode()
    commands = CRASHING.format(crash=crash, asked=asked, report=report, dumpable=DUMPABLE)
    return engine_in(folder, commands, f"{sys.executable} -IS")


each_crash = pytest.mark.parametrize("crash", CRASHES)


@each_crash
def test_an_engine_that_crashes_while_it_hears_leaves_no_turns_and_one_warning(
    tmp_path: Path, log: pytest.LogCaptureFixture, crash: str
) -> None:
    turns = heard(crashing_engine(tmp_path, crash, False))
    warned = warnings(log)
    assert (turns, len(warned)) == ([], 1), (
        f"E2: an engine that {crash} ended gives the turns {turns} and the warnings {warned}"
    )


@each_crash
def test_an_engine_that_crashes_when_it_is_asked_is_not_installed(
    tmp_path: Path, crash: str
) -> None:
    assert not engine.is_installed(crashing_engine(tmp_path, crash, True)), (
        f"E1: an engine that {crash} ended when it was asked is taken for an installed one"
    )


@each_crash
def test_nothing_is_decoded_for_an_engine_that_crashes_when_it_is_asked(
    tmp_path: Path, crash: str
) -> None:
    started = decoder()
    turns = heard(crashing_engine(tmp_path, crash, True), started)
    assert turns == [] and not started.called, (
        f"E1: for an engine that {crash} ended when it was asked ffmpeg is started: "
        f"{started.call_args_list}, and there are the turns {turns}"
    )


@given(complained=st.binary(min_size=1, max_size=40), status=st.integers(1, 255))
@example(complained=b"\xff\xfe", status=1)
@example(complained=b"out of memory: \xe9\x80\n\xc3", status=1)
@STARTS
def test_what_an_engine_complains_in_any_bytes_leaves_no_turns_and_one_warning(
    log: pytest.LogCaptureFixture, complained: bytes, status: int
) -> None:
    log.clear()
    with TemporaryDirectory() as folder:
        written = Path(folder) / "complained"
        written.write_bytes(complained)
        turns = heard(engine_in(Path(folder), f"{CAN_RUN}\ncat '{written}' >&2\nexit {status}"))
    warned = warnings(log)
    assert (turns, len(warned)) == ([], 1), (
        f"E2: an engine that failed after it wrote {complained!r} on its standard error gives the "
        f"turns {turns} and the warnings {warned}"
    )
