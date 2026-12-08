import array
import itertools
import json
import statistics
import struct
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
# The same, at the rate the library codes speech at and with its index before its sound.
KEPT_LIKE = ("-b:a", "24k", "-movflags", "+faststart", *SPEECH)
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
    ("gap.mp4", ("-af", GAP, *KEPT_LIKE), SECONDS + 2),
    ("loud.mp4", ("-b:a", "128k", "-movflags", "+faststart", *SPEECH), SECONDS),
]
MADE = [(name, output) for name, output, _ in RECORDINGS]
# A second of a sound kept for speech holds at most so many bits: those of these recordings,
# coded at 24 kilobits a second, hold about 25,000 to 40,000 with their index.
SPEECH_BITS_AT_MOST = 45_000
# A tone begins after silence, at a moment the test draws, in a recording of a rate it draws,
# and is found where the decoded sound first passes half of its height. A coder's delay that a
# player failed to undo would move it 6.5 ms for Opus and 23 ms for AAC.
TONE = "aevalsrc='if(gte(t,{onset}),sin(2*PI*440*t),0)':s={rate}:d=" + str(SECONDS)
RATES = (8000, 16000, 22050, 32000, 44100, 48000)
DECODED_RATE = 48000
LOUD = 0.5
MOMENT_TOLERANCE = 0.005
# A kept sound, written again as the library does not write one: with its index after its
# sound, with its sound in fragments, or with bytes after its end.
INDEX_AFTER = ("-c:a", "copy", "-f", "mp4")
IN_FRAGMENTS = ("-c:a", "copy", "-movflags", "frag_keyframe+empty_moov", "-f", "mp4")
BYTES_AFTER = b"<html><script></script></html>"
# A picture so small and so seldom that a video of it and of a sound coded for speech holds no
# more bits than the sound alone would hold.
STILL = f"testsrc=size=16x16:rate=1:duration={SECONDS}"
# A sound so long that its coding cannot end in the moments a test takes to look at it.
LONG_SOUND = "sine=frequency=440:sample_rate=44100:duration=60"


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
            "format=format_name,duration,bit_rate:"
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
    kind = report["format"]
    shape = {"format_name": kind["format_name"], "bit_rate": int(kind["bit_rate"]), "steps": steps}
    return {**stream, **shape, "duration": float(kind["duration"])}


def stream_kinds(file: Path) -> list[str]:
    # What each stream of a file holds: sound, picture or other.
    shown = subprocess.run(
        ["ffprobe", "-v", "error", "-of", "json", "-show_entries", "stream=codec_type", str(file)],
        check=True,
        capture_output=True,
    )
    return [stream["codec_type"] for stream in json.loads(shown.stdout)["streams"]]


def top_boxes(file: Path) -> list[bytes]:
    # The kinds of the boxes at the top of an MP4 file, in their order.
    data = file.read_bytes()
    kinds: list[bytes] = []
    at = 0
    while at < len(data):
        length, kind = struct.unpack_from(">I4s", data, at)
        if length == 1:
            (length,) = struct.unpack_from(">Q", data, at + 8)
        kinds.append(kind)
        at += length or len(data) - at
    return kinds


def is_whole(file: Path) -> bool:
    # Whether ffprobe reads a file whole: an MP4 file whose writer has not finished it lacks
    # its index.
    return subprocess.run(["ffprobe", "-v", "error", str(file)], check=False).returncode == 0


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
    with recording.kept_meanwhile(recording.audio_track(file, folder), folder) as kept:
        return kept.sound()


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
def test_the_sound_kept_of_a_recording_is_opus_for_speech_index_first_whole_from_zero(
    tmp_path: Path, name: str, output: tuple[str, ...], runs: float
) -> None:
    """The sound kept of a recording is Opus in one channel alone in an MP4 file, in no more bits
    than speech is coded in, with its index before its sound and nothing after it, and it starts
    at zero and runs whole without a break."""
    kept = kept_of(made(tmp_path, name, *output), own_folder(tmp_path))
    sound = sound_report(kept.file)
    coded = (sound["format_name"], sound["codec_type"], sound["codec_name"], sound["channels"])
    assert coded == (MP4_FILE, "audio", "opus", 1), (
        f"the sound kept of {name} is not Opus in one channel alone in an MP4 file: {coded}"
    )
    assert sound["bit_rate"] <= SPEECH_BITS_AT_MOST, (
        f"a second of the sound kept of {name} holds {sound['bit_rate']} bits"
    )
    boxes = top_boxes(kept.file)
    assert boxes.index(b"moov") < boxes.index(b"mdat") and boxes[-1] == b"mdat", (
        f"the sound kept of {name} does not hold its index before its sound alone: {boxes}"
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


@pytest.mark.parametrize(
    ("variant", "written"),
    [("index after", INDEX_AFTER), ("fragments", IN_FRAGMENTS), ("bytes after", ())],
)
def test_opus_in_one_channel_not_written_as_the_library_writes_it_is_coded_anew(
    tmp_path: Path, variant: str, written: tuple[str, ...]
) -> None:
    """A kept sound written again with its index after its sound, with its sound in fragments,
    or with bytes after its end, is not kept as it came, but coded anew."""
    kept = kept_of(made(tmp_path, "sound.m4a", "-c:a", "aac"), own_folder(tmp_path))
    if written:
        came = rewritten(kept.file, "variant.mp4", *written)
    else:
        came = kept.file.with_name("variant.mp4")
        came.write_bytes(kept.file.read_bytes() + BYTES_AFTER)
    again = kept_of(came, own_folder(tmp_path))
    assert again.file.read_bytes() != came.read_bytes(), (
        f"a kept sound written again with {variant} was kept as it came"
    )


@given(
    onset=st.integers(min_value=4, max_value=100).map(lambda fortieths: fortieths / 40),
    rate=st.sampled_from(RATES),
)
@example(onset=0.1, rate=8000)
@example(onset=2.5, rate=44100)
@settings(
    max_examples=12,
    deadline=None,
    phases=(Phase.explicit, Phase.reuse, Phase.generate),
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_a_tone_begins_in_the_kept_sound_when_it_begins_in_the_recording(
    tmp_path: Path, onset: float, rate: int
) -> None:
    """A tone after silence, beginning at a moment from 0.1 to 2.5 s in steps of 0.025 s, in a
    recording of AAC at 8 to 48 kHz, begins at that moment in the sound kept of it."""
    folder = own_folder(tmp_path)
    toned = made(folder, "tone.m4a", "-c:a", "aac", inputs=(TONE.format(onset=onset, rate=rate),))
    kept = kept_of(toned, folder)
    begun = first_loud(kept.file)
    assert abs(begun - onset) <= MOMENT_TOLERANCE, (
        f"a tone that begins at {onset} s at {rate} Hz begins at {begun} s in the kept sound"
    )


@pytest.mark.parametrize(
    ("coded", "inputs"),
    [
        (("-c:a", "aac"), (PICTURE, SOUND)),
        (KEPT_LIKE, (STILL, SOUND)),
    ],
)
def test_of_a_video_only_the_sound_is_kept(
    tmp_path: Path, coded: tuple[str, ...], inputs: tuple[str, ...]
) -> None:
    """Of a video, whether its sound is AAC or Opus in one channel, only the sound is heard and
    kept."""
    video = made(tmp_path, "talk.mp4", "-c:v", "mpeg4", *coded, inputs=inputs)
    audio = recording.audio_track(video, tmp_path)
    assert stream_kinds(audio.file) == ["audio"], f"a video's picture was heard: {coded}"
    with recording.kept_meanwhile(audio, tmp_path) as kept:
        sound = kept.sound()
    assert stream_kinds(sound.file) == ["audio"], f"a video's picture was kept: {coded}"


def test_a_sound_is_coded_while_its_caller_goes_on_and_not_on_once_the_caller_fails(
    tmp_path: Path,
) -> None:
    """The coding of a kept sound goes on while its caller does, and ends when the caller fails
    before it is done."""
    heard = recording.audio_track(
        made(tmp_path, "long.m4a", "-c:a", "aac", inputs=(LONG_SOUND,)), tmp_path
    )
    with pytest.raises(LookupError), recording.kept_meanwhile(heard, tmp_path) as kept:
        whole_at_once = is_whole(kept.track.file)
        raise LookupError
    assert not whole_at_once, "the caller of a coding waited for it to end"
    assert not is_whole(kept.track.file), "a coding went on to its end after its caller failed"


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
