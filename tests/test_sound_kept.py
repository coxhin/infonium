import subprocess
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryFile
from threading import Barrier, Thread

import pytest

from infonium import intake, recording, speech
from infonium.speakers.turns import VoiceTurn
from infonium.transcript import Transcript
from tests.naming import answering
from tests.recordings import WITNESS, Way, stood_in
from tests.service import App, stand
from tests.subscribing import answered

# The sound a recording is kept as is coded while what is said in it is heard. A coding stood in
# for here and the speaker engine wait at a meeting for each other, which lets them on only where
# both are at work at once. A program that fails as it starts stands in for an ffmpeg that cannot
# code the sound.
MEETING_SECONDS = 10.0
FAILING = ["false"]


@pytest.mark.parametrize("way", Way)
def test_the_sound_of_a_recording_is_coded_while_it_is_heard(
    app: App, monkeypatch: pytest.MonkeyPatch, way: Way
) -> None:
    """A recording, however it comes, whose sound is coded only while its voices are heard, and
    whose voices are heard only while its sound is coded, is read."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    meeting = Barrier(2, timeout=MEETING_SECONDS)

    @contextmanager
    def coded_meanwhile(
        audio: recording.AudioTrack, directory: Path
    ) -> Iterator[recording.KeptSound]:
        coder = Thread(target=meeting.wait)
        coder.start()
        try:
            yield recording.KeptAsHeard(audio)
        finally:
            coder.join()

    def heard(audio: recording.AudioTrack, engine: Path) -> list[VoiceTurn]:
        meeting.wait()
        return recordings.heard_turns(audio, engine)

    monkeypatch.setattr(recording, "kept_meanwhile", coded_meanwhile)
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
    """A recording, however it comes, whose sound FFmpeg fails to code for keeping as its voices
    begin to be heard ends as a failed reading, and its words are not recognised after that."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    recognised: list[Path] = []

    @contextmanager
    def failed_at_once(
        audio: recording.AudioTrack, directory: Path
    ) -> Iterator[recording.KeptSound]:
        with TemporaryFile() as complaints, subprocess.Popen(FAILING, stderr=complaints) as coder:
            coder.wait()
            yield recording.CodedForKeeping(audio, coder, complaints)

    def transcribe(
        audio: recording.AudioTrack, recogniser: speech.Recogniser, changes: Sequence[float]
    ) -> Transcript:
        recognised.append(audio.file)
        return recordings.transcribe(audio, recogniser, changes)

    monkeypatch.setattr(recording, "kept_meanwhile", failed_at_once)
    monkeypatch.setattr(speech, "transcribe", transcribe)
    published = recordings.publish(app, WITNESS, way)
    entry = answered(app.link(published.address), "importing a recording by its address")
    ended = app.settled(entry["id"])
    assert stand(ended) == "unread/failed", (
        f"{way} was read though its sound was not coded for keeping: {ended['reading']}"
    )
    assert not recognised, f"the words of {way} were recognised after its coding had failed"
