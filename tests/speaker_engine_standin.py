import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock, patch

from infonium.recording import AUDIO_MEDIA_TYPE, AudioTrack
from infonium.speakers import engine
from infonium.speakers.turns import VoiceTurn

# Stand-ins for the speaker engine, programs written for each judgment, and one for ffmpeg, which
# decodes a recording before the engine hears it.

# What a stand-in does when it is started without a file, unless a test gives another: it says
# that it can run.
CAN_RUN = "[ $# -gt 0 ] || exit 0"
NO_VOICES = json.dumps({"turns": []})


def engine_in(folder: Path, commands: str, interpreter: str = "/bin/sh") -> Path:
    # A program that a shell runs the commands of.
    program = folder / "engine"
    program.write_text(f"#!{interpreter}\n{commands}\n")
    program.chmod(0o755)
    return program


def told(report: str) -> str:
    # The command by which a stand-in writes a report, whatever it holds.
    return f"cat <<'REPORT'\n{report}\nREPORT"


def report_of(turns: list[VoiceTurn]) -> str:
    return json.dumps({"turns": [turn.model_dump() for turn in turns]})


def decoder() -> Mock:
    # A stand-in for ffmpeg's start, which says that it decoded the sound.
    return Mock(return_value=CompletedProcess(["ffmpeg"], 0, b"", b""))


def heard(program: Path, started: Mock | None = None) -> list[VoiceTurn]:
    audio = AudioTrack(file=program.with_name("sound.m4a"), media_type=AUDIO_MEDIA_TYPE)
    with patch.object(engine, "run_on", started or decoder()):
        return engine.heard_turns(audio, program)
