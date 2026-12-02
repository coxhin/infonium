import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from infonium import intake
from infonium.speakers import engine as speaker_engine
from tests.naming import answering, document_view, imported, names_settled, read_again
from tests.recordings import FEW_EXAMPLES, Talk, Way, stood_in, talks
from tests.service import App, stand
from tests.subscribing import answered

# The judgments of K7: what becomes of a recording's reading where a signal ends the speaker engine,
# one that is sent to it or one that it ends by as it fails by itself.

# Programs that are an installed engine, and that a signal ends where they are given a sound. Of one
# that fails by itself nothing is dumped, which the machine would keep.
STOPPED_ENGINE = "#!/bin/sh\n[ $# -eq 0 ] || kill -s {signal} $$\n"
NO_DUMP = 4
CRASHING_ENGINE = f"""\
#!{sys.executable}
import ctypes, os, signal, sys
if len(sys.argv) > 1:
    ctypes.CDLL(None).prctl({NO_DUMP}, 0)
    os.kill(os.getpid(), signal.SIG{{signal}})
"""
SENT = ("TERM", "KILL", "HUP", "INT", "PIPE", "ALRM", "USR1", "USR2")
OF_A_CRASH = ("ILL", "TRAP", "ABRT", "BUS", "FPE", "SEGV", "SYS")
# How many recordings are read for each signal.
OF_EACH_SIGNAL = settings(parent=FEW_EXAMPLES, max_examples=3)


def heard_by(patched: pytest.MonkeyPatch, folder: Path, program: str) -> None:
    # The voices of every recording are heard by an engine that runs this program.
    engine = folder / "engine"
    engine.write_text(program)
    engine.chmod(0o755)
    patched.setattr(speaker_engine, "run_on", lambda *given: subprocess.CompletedProcess([], 0))
    patched.setattr(
        intake, "heard_turns", lambda audio, _engine: speaker_engine.heard_turns(audio, engine)
    )


@pytest.mark.parametrize("signal", SENT)
@given(talk=talks(2, 2), way=st.sampled_from(Way), was_read=st.booleans())
@OF_EACH_SIGNAL
def test_a_recording_read_on_an_engine_stopped_by_a_signal_ends_as_a_failed_reading(
    app: App,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signal: str,
    talk: Talk,
    way: Way,
    was_read: bool,
) -> None:
    """K7: a recording of two speakers, however it comes, whose voices an engine hears that a
    signal sent to it stops ends as a failed reading, whether it was read before or not."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk, way)
    if was_read:
        imported(app, published)
    with monkeypatch.context() as patched:
        heard_by(patched, tmp_path, STOPPED_ENGINE.format(signal=signal))
        entry = answered(app.link(published.address), "importing a recording by its address")
        ended = app.settled(entry["id"])
    assert stand(ended) == ("read/failed" if was_read else "unread/failed"), (
        f"K7: {way} read on an engine stopped by SIG{signal} did not end as a failed reading: "
        f"{ended['reading']}"
    )


@given(talk=talks(2, 2), signal=st.sampled_from(SENT))
@FEW_EXAMPLES
def test_a_reading_on_an_engine_stopped_by_a_signal_leaves_the_document_read_before(
    app: App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, talk: Talk, signal: str
) -> None:
    """K7: a recording of two speakers, read before, whose voices an engine hears that a signal
    sent to it stops as it is read again, is answered as it was read, with its speakers."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    names_settled(app, read)
    before = document_view(app, read.item)
    with monkeypatch.context() as patched:
        heard_by(patched, tmp_path, STOPPED_ENGINE.format(signal=signal))
        answered(app.client.post(f"/api/items/{read.item}/reading"), "reading a recording again")
        app.settled(read.item)
    assert document_view(app, read.item) == before, (
        f"K7: a reading that SIG{signal} failed changed the document read before"
    )


@pytest.mark.parametrize("signal", OF_A_CRASH)
@given(talk=talks(2, 2), way=st.sampled_from(Way))
@OF_EACH_SIGNAL
def test_a_recording_whose_engine_fails_by_itself_is_the_same_document_as_without_it(
    app: App,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signal: str,
    talk: Talk,
    way: Way,
) -> None:
    """K7: a recording of two speakers, however it comes, whose voices an engine hears that ends by
    a signal as it fails by itself is read, into the same document as without the engine."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk, way)
    recordings.change(published, talk, has_engine=False)
    read = imported(app, published)
    before = document_view(app, read.item)
    with monkeypatch.context() as patched:
        heard_by(patched, tmp_path, CRASHING_ENGINE.format(signal=signal))
        read_again(app, read.item)
    assert document_view(app, read.item) == before, (
        f"K7: {way} read on an engine that ended by SIG{signal} as it failed by itself is not the "
        "same document as without the engine"
    )
