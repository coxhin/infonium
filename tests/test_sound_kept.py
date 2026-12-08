import subprocess
from pathlib import Path
from threading import Barrier

import pytest

from infonium import intake, recording
from infonium.recording import AudioTrack
from infonium.speakers.turns import VoiceTurn
from tests.naming import answering
from tests.recordings import WITNESS, Way, stood_in
from tests.service import App, stand
from tests.subscribing import answered

# The sound a recording is kept as is coded while what is said in it is heard. The coding and the
# speaker engine stood in for here wait at a meeting for each other, which lets them on only where
# both are at work at once.
MEETING_SECONDS = 10.0


@pytest.mark.parametrize("way", Way)
def test_the_sound_of_a_recording_is_coded_while_it_is_heard(
    app: App, monkeypatch: pytest.MonkeyPatch, way: Way
) -> None:
    """A recording, however it comes, whose sound is coded only while its voices are heard, and
    whose voices are heard only while its sound is coded, is read."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    meeting = Barrier(2, timeout=MEETING_SECONDS)

    def coded(audio: AudioTrack, directory: Path) -> AudioTrack:
        meeting.wait()
        return audio

    def heard(audio: AudioTrack, engine: Path) -> list[VoiceTurn]:
        meeting.wait()
        return recordings.heard_turns(audio, engine)

    monkeypatch.setattr(recording, "kept_sound", coded)
    monkeypatch.setattr(intake, "heard_turns", heard)
    published = recordings.publish(app, WITNESS, way)
    entry = answered(app.link(published.address), "importing a recording by its address")
    ended = app.settled(entry["id"])
    assert stand(ended) == "read/settled", (
        f"{way} was not read with its sound coded while its voices were heard: {ended['reading']}"
    )


@pytest.mark.parametrize("way", Way)
def test_a_recording_whose_sound_is_not_coded_is_not_read(
    app: App, monkeypatch: pytest.MonkeyPatch, way: Way
) -> None:
    """A recording, however it comes, whose sound FFmpeg fails to code for keeping ends as a
    failed reading."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))

    def failed(audio: AudioTrack, directory: Path) -> AudioTrack:
        raise subprocess.CalledProcessError(1, ["ffmpeg"])

    monkeypatch.setattr(recording, "kept_sound", failed)
    published = recordings.publish(app, WITNESS, way)
    entry = answered(app.link(published.address), "importing a recording by its address")
    ended = app.settled(entry["id"])
    assert stand(ended) == "unread/failed", (
        f"{way} was read though its sound was not coded for keeping: {ended['reading']}"
    )
