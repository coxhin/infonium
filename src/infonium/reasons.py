import logging
import subprocess
import sys
from pathlib import PurePosixPath

import openai

from infonium import lineage, recording
from infonium.document import WORD_GAP, ToldFailure, error_text
from infonium.language_model import MODEL_FAILURES
from infonium.library import is_admin

# The most that is kept of the reason of a failure, and what stands for the rest.
REASON_LIMIT_CHARACTERS = 500
CUT_SHORT = "\N{HORIZONTAL ELLIPSIS}"
# What a reader other than the admin is told of a failure whose reason infonium does not word
# itself: a model's, whose reason names its endpoint or holds what the endpoint answered, and
# any other, as a program's, whose reason is what the program wrote.
MODEL_FAILED = "the model gave no usable answer; infonium's log holds why"
WITHHELD = "something infonium relies on failed; infonium's log holds why"

logger = logging.getLogger(__name__)


def asked_address(error: openai.APIError) -> str:
    # Where a request went, without the parts of an address that may hold a secret.
    return str(error.request.url.copy_with(userinfo=b"", query=None))


def program_name(command: object) -> str:
    # The program a command line starts, by its name alone: the rest of the line names files
    # of the work folder, which say nothing to a person. Where Python runs a module, the
    # module is the program.
    match command:
        case [sys.executable, lineage.RUN_AS_MODULE, module, *_]:
            return str(module)
        case [first, *_]:
            return PurePosixPath(str(first)).name
        case _:
            return PurePosixPath(str(command)).name


def last_line(written: str | bytes | None) -> str:
    # The last line a program wrote, without the mark ffmpeg begins a line with; empty where it
    # wrote nothing.
    text = written.decode(errors="replace") if isinstance(written, bytes) else written or ""
    return recording.COMPLAINER.sub("", next(reversed(text.strip().splitlines()), ""))


def said_of(error: BaseException) -> str:
    # An error's own text is the reason, but for the kinds that leave the reason out of it.
    # A program that fails says why in what it writes, not in the error that reports how it
    # exited, so its last written line is the reason, without the mark ffmpeg begins a line
    # with; a program that ended without a word, or ran out of time, is named with how it
    # ended. A request that a service refused does not carry what the service answered, and
    # one that no service answered does not say which service that was, so the reason gives
    # the address and the answer.
    if isinstance(error, subprocess.CalledProcessError):
        ended = f"{program_name(error.cmd)} ended with status {error.returncode}"
        said = last_line(error.stderr) or ended
    elif isinstance(error, subprocess.TimeoutExpired):
        said = f"{program_name(error.cmd)} took longer than {error.timeout:g} seconds"
    elif isinstance(error, openai.APIStatusError):
        said = f"{asked_address(error)} answered {error.status_code}: {error.response.text}"
    elif isinstance(error, openai.APIConnectionError):
        said = f"{asked_address(error)} did not answer: {error}"
    else:
        said = error_text(error)
    return said


def one_line(said: str) -> str:
    # A reason as it is kept: one line of a length a person reads, as a service may answer with
    # a whole page.
    line = WORD_GAP.join(said.split())
    cut = len(line) > REASON_LIMIT_CHARACTERS
    return f"{line[:REASON_LIMIT_CHARACTERS]}{CUT_SHORT}" if cut else line


def failure_reason(error: BaseException) -> str:
    return one_line(said_of(error))


def shared_reason(error: BaseException) -> str:
    # What a reader other than the admin is told of a failure: of one infonium words itself,
    # the form that names nothing of this machine or its services; of a model's, that it gave
    # no usable answer; and of any other, that something failed.
    if isinstance(error, ToldFailure):
        return error.shared
    if isinstance(error, MODEL_FAILURES):
        return MODEL_FAILED
    return WITHHELD


def told_reason(error: BaseException, owner: str | None) -> str:
    # What the reader of an owner is told of a failure: the admin, its whole reason; any other
    # reader, its shared form, the whole reason going to the log with the owner's id, as a
    # reason is kept.
    said = said_of(error)
    if is_admin(owner):
        return said
    shared = shared_reason(error)
    if shared != said:
        logger.info(
            "the owner %s is told of a failure only that %s: %s", owner, shared, one_line(said)
        )
    return shared


def kept_reason(error: BaseException, owner: str) -> str:
    # What the reader of an owner is told of a failure, as it is kept.
    return one_line(told_reason(error, owner))
