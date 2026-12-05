import logging
import re
import subprocess
import sys
from pathlib import PurePosixPath

import httpx2
import openai

from infonium import lineage, recording
from infonium.document import WORD_GAP, ToldFailure, error_text
from infonium.language_model import MODEL_FAILURES, UnstructuredCompletion
from infonium.library import is_admin

# The most that is kept of the reason of a failure, and what stands for the rest.
REASON_LIMIT_CHARACTERS = 500
CUT_SHORT = "\N{HORIZONTAL ELLIPSIS}"
# What a reader other than the admin is told of a failure whose reason infonium does not word
# itself: a model's, whose reason names its endpoint or holds what the endpoint answered, and
# any other, as a program's, whose reason is what the program wrote.
MODEL_FAILED = "the model gave no usable answer; infonium's log holds why"
WITHHELD = "something infonium relies on failed; infonium's log holds why"
# What every reason a reader is told, the admin's too, calls a model's endpoint in place of its
# address. The address may be a relay's, which no page is to show; the service's log holds it.
MODEL_ENDPOINT = "the model's endpoint"
# How the paths end at which OpenAI's API is asked to transcribe and to embed. The engines asked
# there keep their addresses in the admin's reasons: they are the admin's own services, which the
# admin tells apart by them. Any other request through the API asks a model.
ENGINE_PATH_ENDS = ("/audio/transcriptions", "/embeddings")
# A name written in a text stands on its own where it is not part of a longer word. Before it
# stands no letter, digit, underscore or hyphen, but as the end of an escape, of JSON's, as `\n`
# or `\u0027`, or of an address's, as `%2F`; after it none of them, nor a dot with one of them
# after the dot, as `http://api` begins `http://api.example.test`, another address. A name may end
# a longer one, as the relay's host ends the names of the hosts below it.
NAME_PART = r"A-Za-z0-9_\-"
BEFORE_A_NAME = (
    rf"(?:(?<![{NAME_PART}])|(?<=\\[bfnrt])|(?<=\\u[0-9A-Fa-f]{{4}})|(?<=%[0-9A-Fa-f]{{2}}))"
)
AFTER_A_NAME = rf"(?![{NAME_PART}]|\.[{NAME_PART}])"
# Where a host of one word stands in an address: after a scheme's slashes, as JSON may write them,
# or after a user's name, or before a port. Elsewhere the same word may be one of what was said.
IN_AN_ADDRESS = (r"(?:(?<=//)|(?<=\\/\\/)|(?<=@))", r"(?=:\d)")
# How a reason of a failed request through OpenAI's API begins: the address the request went to,
# then what came of it. A reason kept before a model's endpoint was left unnamed may begin so.
ASKED_HEAD = re.compile(r"(?P<address>https?://\S+) (?:answered \d{3}: |did not answer: )")

logger = logging.getLogger(__name__)


def asked_address(error: openai.APIError) -> str:
    # Where a request went, without the parts of an address that may hold a secret.
    return str(error.request.url.copy_with(userinfo=b"", query=None))


def endpoint_of(error: BaseException) -> httpx2.URL | None:
    # The address of the endpoint a failure came from, where it came from one: of a request
    # through OpenAI's API, as it was sent, or of a reply in which the endpoint told why it failed.
    if isinstance(error, openai.APIError):
        return error.request.url
    if isinstance(error, UnstructuredCompletion):
        return error.endpoint
    return None


def one_word(host: str) -> bool:
    # Whether a host is a name of one word, as a name of a local network is.
    return re.fullmatch(f"[{NAME_PART}]+", host) is not None


def address_forms(address: httpx2.URL) -> list[str]:
    # The ways an address may be written, the longest first, as it was given and with its host
    # without a last dot: whole, without the parts that may hold a secret, without its last slash,
    # its origin with either scheme, its host and port, and its host, but a host of one word.
    forms = set()
    for written in (address, address.copy_with(host=address.host.rstrip("."))):
        bare = written.copy_with(userinfo=b"", query=None, fragment=None)
        netloc = written.netloc.decode()
        forms |= {str(written), str(bare), str(bare).rstrip("/"), netloc, written.host}
        forms |= {f"http://{netloc}", f"https://{netloc}"}
        if one_word(written.host):
            forms.discard(written.host)
    return sorted(forms - {""}, key=len, reverse=True)


def with_endpoint_unnamed(said: str, endpoint: httpx2.URL) -> str:
    # What is said, with a model's endpoint called MODEL_ENDPOINT wherever a form of its address
    # stands on its own, and its host of one word where it stands in an address, written in any
    # case. The names are looked for together, the longest first, so that nothing put in is
    # looked into again. An engine keeps its address.
    if endpoint.path.rstrip("/").endswith(ENGINE_PATH_ENDS):
        return said
    forms = "|".join(re.escape(form) for form in address_forms(endpoint))
    names = [f"{BEFORE_A_NAME}(?:{forms}){AFTER_A_NAME}"]
    host = endpoint.host.rstrip(".")
    if one_word(host):
        after_a_scheme, before_a_port = IN_AN_ADDRESS
        word = re.escape(host)
        names += [f"{after_a_scheme}{word}{AFTER_A_NAME}", f"{BEFORE_A_NAME}{word}{before_a_port}"]
    return re.sub("|".join(names), MODEL_ENDPOINT, said, flags=re.IGNORECASE)


def shown_reason(kept: str) -> str:
    # A kept reason as a reader is shown it now: one kept before a model's endpoint was left
    # unnamed, which begins with the address a request went to, calls that endpoint
    # MODEL_ENDPOINT, as a reason kept since does.
    head = ASKED_HEAD.match(kept)
    if head is None:
        return kept
    try:
        asked = httpx2.URL(head["address"])
    except httpx2.InvalidURL:
        return kept
    return with_endpoint_unnamed(kept, asked)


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
    # What the reader of an owner is told of a failure: the admin, its whole reason, but for the
    # address of a model's endpoint; any other reader, its shared form. The whole reason goes to
    # the log with the owner's id, as a reason is kept, wherever a reader is told less.
    said = said_of(error)
    endpoint = endpoint_of(error)
    if not is_admin(owner):
        told = shared_reason(error)
    elif endpoint is not None:
        told = with_endpoint_unnamed(said, endpoint)
    else:
        return said
    if told != said:
        logger.info(
            "the owner %s is told of a failure only that %s: %s", owner, told, one_line(said)
        )
    return told


def kept_reason(error: BaseException, owner: str) -> str:
    # What the reader of an owner is told of a failure, as it is kept.
    return one_line(told_reason(error, owner))
