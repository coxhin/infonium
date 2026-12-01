import logging
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel, ValidationError

from infonium import lineage
from infonium.document import UnreadableSource
from infonium.reasons import failure_reason
from infonium.recording import (
    CONVERSION_LIMIT_SECONDS,
    FFMPEG,
    LOCAL_FILE,
    AudioTrack,
    run_on,
)
from infonium.speakers.turns import VoiceTurn

# The speaker engine is a program with dependencies of its own, which hears a recording in the
# one form all of them hear: one channel, 16,000 samples a second, each a whole number of two
# bytes, in a WAV file. Started without a file it says whether it can run, by how it ends.
HEARD_AS = ["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"]
SOUND_FILE = "voices.wav"
REPORT_FILE = "report.json"
COMPLAINTS_FILE = "complaints"
# It takes, of infonium's environment, the PATH, and is given how many threads it may compute
# with and that it is to look for its model nowhere but on this machine.
ENGINE_TAKES = re.compile(lineage.SEARCH_PATH)
ENGINE_THREADS = "8"
ENGINE_GIVEN = {
    "OMP_NUM_THREADS": ENGINE_THREADS,
    "MKL_NUM_THREADS": ENGINE_THREADS,
    "OPENBLAS_NUM_THREADS": ENGINE_THREADS,
    "HF_HUB_OFFLINE": "1",
}
READY_LIMIT_SECONDS = 10.0
# The longest the engine may take. An hour of sound takes it 43 seconds.
ENGINE_LIMIT_SECONDS = 1800.0
NOT_INSTALLED = "the speaker engine %s is not installed: a recording is read without its speakers"
WITHOUT_SPEAKERS = "the speaker engine failed, and a recording is read without its speakers: %s"
STOPPED = "the speaker engine was stopped by {signal}"

logger = logging.getLogger(__name__)


class EngineReport(BaseModel):
    # What the engine writes of a recording: when each voice in it speaks, in any order.
    turns: list[VoiceTurn]


def is_installed(engine: Path) -> bool:
    if shutil.which(engine) is None:
        return False
    with lineage.started(
        [engine],
        ENGINE_TAKES,
        ENGINE_GIVEN,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as asked:
        return asked.wait(timeout=READY_LIMIT_SECONDS) == 0


def engine_report(sound: Path, engine: Path, folder: Path) -> EngineReport:
    # What the engine reports of a sound. It leads a session of its own, so that a signal to
    # infonium's process group does not stop it, and ends when infonium is gone.
    report, complaints = folder / REPORT_FILE, folder / COMPLAINTS_FILE
    command = [engine, sound]
    with (
        report.open("wb") as reporting,
        complaints.open("wb") as complaining,
        lineage.started_in_own_session(
            command, ENGINE_TAKES, ENGINE_GIVEN, stdout=reporting, stderr=complaining
        ) as running,
    ):
        status = running.wait(timeout=ENGINE_LIMIT_SECONDS)
    if status < 0:
        raise UnreadableSource(STOPPED.format(signal=lineage.signal_name(-status)))
    if status > 0:
        raise subprocess.CalledProcessError(status, command, stderr=complaints.read_bytes())
    return EngineReport.model_validate_json(report.read_bytes())


def heard_turns(audio: AudioTrack, engine: Path) -> list[VoiceTurn]:
    # When each voice speaks in the kept sound of a recording. Where the engine is not installed,
    # fails by itself, takes too long or reports what is no report, nothing is known of the
    # voices and the recording is read without its speakers, which the log says. An engine that
    # is stopped by a signal fails the reading: a recording read without its speakers because
    # someone stopped the engine would look as if it had none.
    if not is_installed(engine):
        logger.info(NOT_INSTALLED, engine)
        return []
    with TemporaryDirectory(dir=audio.file.parent) as directory:
        sound = Path(directory) / SOUND_FILE
        run_on(
            audio.file, [*FFMPEG, *HEARD_AS, f"{LOCAL_FILE}:{sound}"], CONVERSION_LIMIT_SECONDS
        ).check_returncode()
        try:
            return engine_report(sound, engine, Path(directory)).turns
        except (subprocess.SubprocessError, ValidationError) as failure:
            logger.warning(WITHOUT_SPEAKERS, failure_reason(failure))
            return []
