import array
import itertools
import json
import statistics
import subprocess
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from hypothesis import HealthCheck, Phase, example, given, settings
from hypothesis import strategies as st

from infonium import recording
from infonium.document import UnreadableSource

pytestmark = pytest.mark.ffmpeg

SECONDS = 3.0
# How far the length of a sound of a recording may stray from the sound made: a coder pads its
# last frame, of 1024 samples for AAC and 960 for Opus, under 0.03 s.
LENGTH_TOLERANCE = 0.1
SOUND = f"sine=frequency=440:sample_rate=44100:duration={SECONDS}"
PICTURE = f"testsrc=size=64x48:rate=5:duration={SECONDS}"
REFUSED_WAV = "infonium cannot read this WAV file"
# Sound whose packets jump two seconds ahead after its 60th frame.
GAP = "asetpts='if(gte(N,60),PTS+2/TB,PTS)'"
# Opus in one channel, alone in an MP4 file: sound as the library keeps it, by the name ffprobe
# gives the reader of such files and the media type the reader is served.
SPEECH = ("-ac", "1", "-c:a", "libopus", "-f", "mp4")
MP4_FILE = "mov,mp4,m4a,3gp,3g2,mj2"
KEPT_TYPE = "audio/mp4"
# Each recording as FFmpeg makes it, and how long its sound runs from its first packet to its
# last: a gap in the times of its packets is kept as silence.
RECORDINGS = [
    ("sound.m4a", ("-c:a", "aac"), SECONDS),
    ("sound.mp3", ("-c:a", "libmp3lame"), SECONDS),
    ("sound.ogg", ("-c:a", "libvorbis"), SECONDS),
    ("sound.opus", ("-c:a", "libopus"), SECONDS),
    ("sound.flac", ("-c:a", "flac"), SECONDS),
    ("sound.wav", ("-c:a", "pcm_s16le"), SECONDS),
    ("mp3.wav", ("-c:a", "libmp3lame", "-f", "wav"), SECONDS),
    ("late.m4a", ("-af", "asetpts=PTS+2/TB", "-c:a", "aac"), SECONDS),
    ("gap.m4a", ("-af", GAP, "-c:a", "aac"), SECONDS + 2),
    ("gap.mka", ("-af", GAP, "-c:a", "aac"), SECONDS + 2),
    ("speech.mp4", SPEECH, SECONDS),
    ("stereo.mp4", ("-ac", "2", "-c:a", "libopus", "-f", "mp4"), SECONDS),
    ("gap.mp4", ("-af", GAP, *SPEECH), SECONDS + 2),
]
MADE = [(name, output) for name, output, _ in RECORDINGS]
# A tone begins after silence, at a moment the test draws, and is found where the decoded sound
# first passes half of its height. A coder's delay that a player failed to undo would move it
# 6.5 ms for Opus and 23 ms for AAC.
TONE = "aevalsrc='if(gte(t,{onset}),sin(2*PI*440*t),0)':s=44100:d=" + str(SECONDS)
DECODED_RATE = 48000
LOUD = 0.5
MOMENT_TOLERANCE = 0.005


def made(folder: Path, name: str, *output: str, inputs: tuple[str, ...] = (SOUND,)) -> Path:
    # A recording FFmpeg makes from its own test sources, with the options given for its output.
    file = folder / name
    sources = [option for source in inputs for option in ("-f", "lavfi", "-i", source)]
    subprocess.run(["ffmpeg", "-v", "error", "-y", *sources, *output, str(file)], check=True)
    return file


def rewritten(source: Path, name: str, *output: str) -> Path:
    file = source.with_name(name)
    command = ["ffmpeg", "-v", "error", "-y", "-i", str(source), *output, str(file)]
    subprocess.run(command, check=True)
    return file


def sound_report(file: Path) -> dict[str, Any]:
    # The one stream of a file of sound, the reader of the file, how long it lasts, and the steps
    # between its packets.
    shown = subprocess.run(
        [
            "ffprobe", "-v", "error", "-of", "json", "-show_entries",
            "format=format_name,duration:"
            "stream=codec_type,codec_name,profile,channels,start_time:packet=dts_time",
            str(file),
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    report = json.loads(shown.stdout)
    [stream] = report["streams"]
    times = [float(packet["dts_time"]) for packet in report["packets"]]
    steps = [later - earlier for earlier, later in itertools.pairwise(times)]
    shape = {"format_name": report["format"]["format_name"], "steps": steps}
    return {**stream, **shape, "duration": float(report["format"]["duration"])}


def assert_whole_from_zero(sound: dict[str, Any], called: str, runs: float) -> None:
    assert float(sound["start_time"]) == 0, f"{called} does not start at zero"
    assert max(sound["steps"]) <= 2 * statistics.median(sound["steps"]), (
        f"{called} breaks off for {max(sound['steps']):.3f} s"
    )
    assert abs(sound["duration"] - runs) <= LENGTH_TOLERANCE, (
        f"{called} lasts {sound['duration']} s, where it runs {runs} s"
    )


def own_folder(parent: Path) -> Path:
    # A folder for one reading of a recording, which writes its sounds under the same names as
    # every other.
    folder = parent / uuid4().hex
    folder.mkdir()
    return folder


def kept_of(file: Path, folder: Path) -> recording.AudioTrack:
    # The sound the library keeps of a recording, heard and kept in a folder of its own.
    return recording.kept_sound(recording.audio_track(file, folder), folder)


def first_loud(file: Path) -> float:
    # When the decoded sound of a file first passes half of its height, in seconds.
    decoded = subprocess.run(
        [
            "ffmpeg", "-v", "error", "-i", str(file), "-ac", "1", "-ar", str(DECODED_RATE),
            "-f", "f32le", "-",
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    samples = array.array("f", decoded.stdout)
    loud = [number for number, sample in enumerate(samples) if abs(sample) > LOUD]
    assert loud, f"the tone was lost from {file.name}"
    return loud[0] / DECODED_RATE


@pytest.mark.parametrize(("name", "output", "runs"), RECORDINGS)
def test_the_sound_of_a_recording_is_heard_whole_from_zero_without_a_break(
    tmp_path: Path, name: str, output: tuple[str, ...], runs: float
) -> None:
    audio = recording.audio_track(made(tmp_path, name, *output), tmp_path)
    sound = sound_report(audio.file)
    played = (sound["codec_name"] == "aac" and sound["profile"] in recording.PLAYED_PROFILES) or (
        sound["codec_name"],
        sound["channels"],
    ) == ("opus", 1)
    assert sound["codec_type"] == "audio" and played, (
        f"browsers do not play the sound heard of {name}: {sound['codec_name']}"
    )
    assert_whole_from_zero(sound, f"the sound heard of {name}", runs)
    assert abs(recording.audio_length(audio) - runs) <= LENGTH_TOLERANCE, (
        "the length infonium reads of the heard sound is not the sound's"
    )


@pytest.mark.parametrize(("name", "output", "runs"), RECORDINGS)
def test_the_sound_kept_of_a_recording_is_opus_in_one_channel_whole_from_zero(
    tmp_path: Path, name: str, output: tuple[str, ...], runs: float
) -> None:
    kept = kept_of(made(tmp_path, name, *output), own_folder(tmp_path))
    sound = sound_report(kept.file)
    coded = (sound["format_name"], sound["codec_type"], sound["codec_name"], sound["channels"])
    assert coded == (MP4_FILE, "audio", "opus", 1), (
        f"the sound kept of {name} is not Opus in one channel alone in an MP4 file: {coded}"
    )
    assert kept.media_type == KEPT_TYPE, f"the sound kept of {name} is served as {kept.media_type}"
    assert_whole_from_zero(sound, f"the sound kept of {name}", runs)


@pytest.mark.parametrize(("name", "output"), MADE)
def test_a_recording_is_kept_as_the_same_bytes_each_time(
    tmp_path: Path, name: str, output: tuple[str, ...]
) -> None:
    file = made(tmp_path, name, *output)
    first, second = (kept_of(file, own_folder(tmp_path)) for _ in range(2))
    assert first.file.read_bytes() == second.file.read_bytes(), (
        f"the sound kept of {name} differs between two readings, so the library keeps it twice"
    )


@pytest.mark.parametrize(("name", "output"), MADE)
def test_a_kept_sound_read_again_is_kept_as_it_is(
    tmp_path: Path, name: str, output: tuple[str, ...]
) -> None:
    kept = kept_of(made(tmp_path, name, *output), own_folder(tmp_path))
    again = kept_of(kept.file, own_folder(tmp_path))
    assert again.file.read_bytes() == kept.file.read_bytes(), (
        f"the sound kept of {name}, read again, was coded anew"
    )


@given(onset=st.integers(min_value=4, max_value=100).map(lambda fortieths: fortieths / 40))
@example(onset=0.1)
@example(onset=2.5)
@settings(
    max_examples=8,
    deadline=None,
    phases=(Phase.explicit, Phase.reuse, Phase.generate),
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_a_tone_begins_in_the_kept_sound_when_it_begins_in_the_recording(
    tmp_path: Path, onset: float
) -> None:
    """A tone after silence, beginning at a moment from 0.1 to 2.5 s in steps of 0.025 s, in a
    recording of AAC, begins at that moment in the sound kept of it."""
    folder = own_folder(tmp_path)
    toned = made(folder, "tone.m4a", "-c:a", "aac", inputs=(TONE.format(onset=onset),))
    kept = kept_of(toned, folder)
    assert abs(first_loud(kept.file) - onset) <= MOMENT_TOLERANCE, (
        f"a tone that begins at {onset} s begins at {first_loud(kept.file)} s in the kept sound"
    )


def test_of_a_video_only_the_sound_is_kept(tmp_path: Path) -> None:
    video = made(tmp_path, "talk.mp4", "-c:v", "mpeg4", "-c:a", "aac", inputs=(PICTURE, SOUND))
    audio = recording.audio_track(video, tmp_path)
    assert sound_report(audio.file)["codec_type"] == "audio", "a video's picture was heard"
    kept = recording.kept_sound(audio, tmp_path)
    assert sound_report(kept.file)["codec_type"] == "audio", "a video's picture was kept"


@pytest.mark.parametrize(("source", "coded"), [("sound.ogg", "libvorbis"), ("sound.m4a", "aac")])
def test_a_wav_whose_sound_does_not_mark_its_frames_is_refused(
    tmp_path: Path, source: str, coded: str
) -> None:
    coded_file = made(tmp_path, source, "-c:a", coded)
    wav = rewritten(coded_file, "kept.wav", "-c:a", "copy", "-f", "wav")
    with pytest.raises(UnreadableSource) as raised:
        recording.audio_track(wav, tmp_path)
    assert str(raised.value).startswith(REFUSED_WAV), (
        f"a WAV of {coded} sound, which marks no frames, was not refused saying why"
    )


@pytest.mark.parametrize(
    ("name", "output", "inputs"),
    [
        ("picture.mp4", ("-c:v", "mpeg4"), (PICTURE,)),
        ("unsounded.m4a", ("-c:a", "aac", "-frames:a", "0"), (SOUND,)),
    ],
)
def test_a_file_without_sound_is_refused(
    tmp_path: Path, name: str, output: tuple[str, ...], inputs: tuple[str, ...]
) -> None:
    silent = made(tmp_path, name, *output, inputs=inputs)
    with pytest.raises(UnreadableSource) as raised:
        recording.audio_track(silent, tmp_path)
    assert str(raised.value) == "no sound in the recording", f"wrongly refused: {raised.value}"


def test_a_recording_is_called_by_its_own_title(tmp_path: Path) -> None:
    titled = made(tmp_path, "sound.m4a", "-c:a", "aac", "-metadata", "title=Night trains")
    assert recording.own_title(titled) == "Night trains", "the recording's own title was lost"
