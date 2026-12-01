import json
import os
import subprocess
import sys
import wave
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from infonium.recording import AUDIO_MEDIA_TYPE, AudioTrack
from infonium.speakers import engine
from tests.speaker_engine_standin import CAN_RUN, NO_VOICES, decoder, engine_in, heard, told

# The judgments of E3: how the speaker engine is run, and what it is given.

# How long a stand-in waits to see whether its standard input ends.
WATCHED_SECONDS = 0.5
# A stand-in that writes what it was started with: whether with a file, which process and which
# session it is, and whether its standard input is open a while later.
OBSERVER = """\
import json, os, select, sys
ended, _, _ = select.select([0], [], [], {seconds})
seen = dict(
    with_file=len(sys.argv) > 1, process=os.getpid(), session=os.getsid(0),
    input_open=not ended,
)
with open({seen!r}, "a") as file:
    print(json.dumps(seen), file=file)
print(json.dumps(dict(turns=[])))
"""


@pytest.fixture
def seen(tmp_path: Path) -> list[dict[str, Any]]:
    # What the stand-in saw when it was asked whether it is installed, and when it was given the
    # recording's sound.
    written, script = tmp_path / "seen", tmp_path / "observer.py"
    script.write_text(OBSERVER.format(seen=str(written), seconds=WATCHED_SECONDS))
    heard(engine_in(tmp_path, f'exec "{sys.executable}" -IS "{script}" "$@"'))
    started: list[dict[str, Any]] = [json.loads(line) for line in written.read_text().splitlines()]
    assert [run["with_file"] for run in started] == [False, True], (
        f"the stand-in was not asked whether it is installed and then given the sound: {started}"
    )
    return started


def test_the_engine_runs_in_a_session_of_its_own(seen: list[dict[str, Any]]) -> None:
    for run in seen:
        assert run["session"] == run["process"], (
            f"E3: the engine, process {run['process']}, runs in the session {run['session']}, not "
            f"in one of its own; infonium's is {os.getsid(0)}"
        )


def test_the_engines_standard_input_stays_open_while_it_runs(seen: list[dict[str, Any]]) -> None:
    for run in seen:
        assert run["input_open"], (
            "E3: the engine's standard input is closed, or holds something to read, while it runs"
        )


# What the engine is given of infonium's environment, and what infonium adds.
THREADS = ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")
name_parts = st.text(st.sampled_from("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"), max_size=8)
variables = st.one_of(
    st.sampled_from(["HOME", "LANG", "LD_LIBRARY_PATH", "PYTHONPATH", "HF_HOME", "HF_TOKEN"]),
    st.sampled_from(["OMP_NUM_THREADS", "HF_HUB_OFFLINE", "CUDA_VISIBLE_DEVICES", "HTTP_PROXY"]),
    st.sampled_from(["OPENAI_API_KEY", "INFONIUM_GLM_API_KEY", "INFONIUM_RSSHUB_ACCESS_KEY"]),
    st.builds("{}KEY{}".format, name_parts, name_parts),
)
# The stand-in as the system starts it, with no shell between that adds variables of its own.
ENVIRONMENT = """\
import pathlib, sys
with open({seen!r}, "ab") as file:
    file.write(pathlib.Path("/proc/self/environ").read_bytes() + b"\\n\\n")
print('{{"turns": []}}')
"""


@given(names=st.lists(variables, min_size=1, max_size=6, unique=True))
@settings(max_examples=5)
def test_the_engine_is_given_the_path_and_the_threads_and_that_it_is_offline_and_nothing_else(
    names: list[str],
) -> None:
    with TemporaryDirectory() as folder:
        seen = Path(folder) / "seen"
        commands = ENVIRONMENT.format(seen=str(seen))
        program = engine_in(Path(folder), commands, f"{sys.executable} -IS")
        with patch.dict(os.environ, dict.fromkeys(names, "standin-7f3a91")):
            heard(program)
        started = [run.strip(b"\0") for run in seen.read_bytes().split(b"\n\n") if run]
    assert len(started) == 2, f"the stand-in was not asked and then given the sound: {started}"
    expected = {
        "PATH": os.environ["PATH"], **dict.fromkeys(THREADS, "8"), "HF_HUB_OFFLINE": "1",
    }  # fmt: skip
    for run in started:
        given_to_it = dict(entry.decode().split("=", 1) for entry in run.split(b"\0"))
        assert given_to_it == expected, (
            f"E3: the engine is given {given_to_it}, not the PATH, eight threads to compute with "
            "by three names, and that it is offline, and nothing else"
        )


# The form in which the engine hears a recording: one channel, 16,000 samples a second, 16 bits.
FORM = {"-ac": "1", "-ar": "16000", "-c:a": "pcm_s16le"}


def test_the_engine_is_given_the_wav_file_that_the_sound_is_decoded_to_in_its_form(
    tmp_path: Path,
) -> None:
    started = decoder()
    heard_as = tmp_path / "heard"
    program = engine_in(tmp_path, f"{CAN_RUN}\necho \"$1\" > '{heard_as}'\n{told(NO_VOICES)}")
    heard(program, started)
    [command] = [call.args[1] for call in started.call_args_list]
    options = dict(pairwise(command))
    form = {option: options.get(option) for option in FORM}
    decoded_to, given_file = command[-1].removeprefix("file:"), heard_as.read_text().strip()
    assert form == FORM and decoded_to == given_file and given_file.endswith(".wav"), (
        f"E3: the engine is given {given_file}, where ffmpeg writes {decoded_to} as {form}, not a "
        "WAV file of one channel, 16,000 samples a second and 16 bits"
    )


@pytest.mark.ffmpeg
def test_the_engine_hears_a_wav_file_of_one_channel_16000_samples_a_second_and_16_bits(
    tmp_path: Path,
) -> None:
    sound, kept = tmp_path / "sound.m4a", tmp_path / "kept.wav"
    source = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=2"]
    subprocess.run(["ffmpeg", "-v", "error", *source, "-ac", "2", str(sound)], check=True)
    audio = AudioTrack(file=sound, media_type=AUDIO_MEDIA_TYPE)
    program = engine_in(tmp_path, f"{CAN_RUN}\ncp \"$1\" '{kept}'\n{told(NO_VOICES)}")
    engine.heard_turns(audio, program)
    with wave.open(str(kept)) as file:
        form = file.getnchannels(), file.getframerate(), 8 * file.getsampwidth()
    assert form == (1, 16_000, 16), (
        f"E3: the engine hears a file of {form}, channels, samples a second and bits"
    )
