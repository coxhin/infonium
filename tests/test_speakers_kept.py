import wave
from collections.abc import Callable, Iterator
from enum import StrEnum
from functools import partial
from http import HTTPStatus
from io import BytesIO
from itertools import accumulate, pairwise
from typing import Any

import httpx2
import pytest
from hypothesis import given
from hypothesis import strategies as st
from openai import OpenAI, OpenAIError
from pydantic import ValidationError

from infonium import api, speech
from infonium.document import Block, Document, Paragraph, document_of
from infonium.language_model import UnreachableModel
from tests.feed_standin import Hold, held_reached
from tests.naming import (
    FAILURES,
    answering,
    document_view,
    imported,
    names_settled,
    namings_asked,
    namings_ended,
    read_again,
    speakers_view,
)
from tests.recordings import (
    ENGINE_IDS,
    FEW_EXAMPLES,
    PROPERTY,
    QUARTER,
    Talk,
    Turn,
    Way,
    announced_talks,
    stood_in,
    talks,
)
from tests.service import App

# The judgments of K1 and K6: what a recording is read into and answered as whatever becomes of its
# speakers' names, and where nobody is told apart or too many are.

# What the client of a model may raise.
ERRORS = (
    OpenAIError,
    UnreachableModel,
    ValueError,
    KeyError,
    RuntimeError,
    OSError,
    TimeoutError,
    MemoryError,
    StopIteration,
)
errors = st.builds(lambda kind, said: kind(said), st.sampled_from(ERRORS), st.text())
# The transcription of a sound as the service makes it, before a test stands anything in for it;
# how much sound lasts a second, how much its decoder gives at a time, and what begins the file a
# recogniser is sent it in.
TRANSCRIBE = speech.transcribe
BYTES_PER_SECOND = 32_000
SLIVER_BYTES = 3_200
WAVE_OPENING = b"RIFF"


class Moment(StrEnum):
    # When the client of a model, from which no reply comes, does what a test has it do.
    MADE = "as it is made"
    ASKED = "as it is asked"
    READ = "as its reply is read"


class ModelDoing:
    def __init__(self, moment: Moment, do: Callable[[], object]) -> None:
        self.moment = moment
        self.do = do

    def replying(self, *asked: object) -> Iterator[object]:
        if self.moment is Moment.ASKED:
            self.do()
        return self.events()

    def events(self) -> Iterator[object]:
        if self.moment is Moment.READ:
            self.do()
        yield from ()


def client_doing(moment: Moment, do: Callable[[], object]) -> Callable[[], ModelDoing]:
    # What makes the client of the model that names speakers, which the service's namer is given
    # in the place of its own.
    def client() -> ModelDoing:
        if moment is Moment.MADE:
            do()
        return ModelDoing(moment, do)

    return client


def raising(error: Exception) -> Callable[[], object]:
    def do() -> object:
        raise error

    return do


def said_in(block: dict[str, Any]) -> list[str]:
    # What is said in each place of a block.
    return [block["text"][place["start"] : place["end"]] for place in block["places"]]


def speakers_of_captions(view: dict[str, Any], talk: Talk) -> dict[str, list[str | None]]:
    # Whom a document gives the words of each caption to: whoever speaks each block that has a
    # place in which they stand.
    spoken = [(words, block["speaker"]) for block in view["blocks"] for words in said_in(block)]
    return {
        said.text: [speaker for words, speaker in spoken if said.text in words]
        for said in talk.captions
    }


# K1: read and answered with numbers, whatever becomes of the names.


@given(talk=talks(2, 5), way=st.sampled_from(Way), moment=st.sampled_from(Moment))
@PROPERTY
def test_speakers_are_numbered_in_the_order_they_first_speak_while_the_model_is_held(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, way: Way, moment: Moment
) -> None:
    """K1: a recording of two to five speakers, however it comes, imported by its address while
    the model's client is held as it is made, as it is asked or as its reply is read, is read, and
    answered with its speakers numbered from 1 in the order they first speak."""
    recordings, hold = stood_in(monkeypatch), Hold()
    app.model.reset(answering({}))
    namings_ended(app, recordings)
    with monkeypatch.context() as patched:
        patched.setattr(api.namer(), "model", client_doing(moment, hold.wait))
        try:
            read = imported(app, recordings.publish(app, talk, way))
            held_reached(hold, "the model that names speakers")
            names = document_view(app, read.item)["speakers"]["names"]
        finally:
            hold.cut_off()
        names_settled(app, read)
    assert names == talk.numbered(), (
        f"K1: the speakers of {way} are not numbered in the order they first speak, "
        f"{talk.speaking()}, while the model is held {moment}: {names}"
    )


@given(talk=talks(2, 5), way=st.sampled_from(Way))
@PROPERTY
def test_what_is_said_is_answered_as_the_speakers_who_says_it(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, way: Way
) -> None:
    """K1: of a recording of two to five speakers, however it comes, imported by its address, the
    document answered gives each caption's words to the speaker in whose turn they are said, and
    to nobody else; where it has no captions, the recogniser hears what is said between two changes
    of speakers as one utterance."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk, way))
    told = speakers_of_captions(document_view(app, read.item), talk)
    assert told == {said.text: [talk.ids[said.voice]] for said in talk.captions}, (
        f"K1: the words of {way} are not answered as those of the speakers who say them: {told}"
    )


def recognised_piece(request: httpx2.Request) -> httpx2.Response:
    # A recogniser that hears words said throughout each sound it is sent: how long it lasts.
    content = request.read()
    with wave.open(BytesIO(content[content.index(WAVE_OPENING) :]), "rb") as sound:
        seconds = sound.getnframes() / sound.getframerate()
    words = {"text": f"{seconds} s.", "start": 0, "end": seconds}
    return httpx2.Response(
        HTTPStatus.OK, json={"segments": [{**words, "no_speech_prob": 0, "avg_logprob": 0}]}
    )


@given(quarters=st.lists(st.integers(8, 32), min_size=2, max_size=4))
@FEW_EXAMPLES
def test_what_each_speaker_says_is_recognised_apart_where_there_are_no_captions(
    app: App, monkeypatch: pytest.MonkeyPatch, quarters: list[int]
) -> None:
    """K1: of a media page without captions, in which two speakers speak in turn two to four times
    for two to eight seconds each, the recogniser is sent the sound of each turn apart, and the
    document gives what it hears in it to the speaker whose turn it is."""
    recordings = stood_in(monkeypatch)
    seconds = [length * QUARTER for length in quarters]
    starts = [*accumulate(seconds, initial=0.0)]
    turns = [
        Turn(voice=number % 2, start=start, end=end)
        for number, (start, end) in enumerate(pairwise(starts))
    ]
    talk = Talk(turns=turns, captions=[], ids=list(ENGINE_IDS[:2]))
    sound = bytes(round(starts[-1] * BYTES_PER_SECOND))
    slivers = [sound[at : at + SLIVER_BYTES] for at in range(0, len(sound), SLIVER_BYTES)]
    client = httpx2.Client(transport=httpx2.MockTransport(recognised_piece))
    monkeypatch.setattr(speech, "transcribe", TRANSCRIBE)
    monkeypatch.setattr(speech, "decoded", lambda audio: (sliver for sliver in slivers))
    monkeypatch.setattr(speech, "OpenAI", partial(OpenAI, http_client=client))
    app.model.reset(answering({}))
    view = document_view(app, imported(app, recordings.publish(app, talk, Way.UNCAPTIONED)).item)
    heard = [(words, block["speaker"]) for block in view["blocks"] for words in said_in(block)]
    assert heard == [
        (f"{length} s.", talk.ids[turn.voice]) for length, turn in zip(seconds, turns, strict=True)
    ], (
        "K1: the sound of each speaker's turn is not recognised apart and given to the speaker: "
        f"{heard} for turns of {seconds}"
    )


@given(talk=talks(2, 5), failure=st.sampled_from(sorted(FAILURES)))
@PROPERTY
def test_a_recording_is_read_with_numbers_whatever_the_model_answers(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, failure: str
) -> None:
    """K1: a recording of two to five speakers whose naming the model fails, in any of the ways
    drawn, is read, and answered with its speakers numbered."""
    recordings = stood_in(monkeypatch)
    app.model.reset(lambda asked: FAILURES[failure])
    read = imported(app, recordings.publish(app, talk))
    names = document_view(app, read.item)["speakers"]["names"]
    assert names == talk.numbered(), (
        f"K1: the speakers of a recording are not numbered where the model answers {failure}: "
        f"{names}"
    )


@given(
    talk=talks(2, 5),
    moment=st.sampled_from(Moment),
    do=errors.map(raising) | st.just(lambda: None),
)
@PROPERTY
def test_a_recording_is_read_with_numbers_whatever_the_models_client_raises(
    app: App,
    monkeypatch: pytest.MonkeyPatch,
    talk: Talk,
    moment: Moment,
    do: Callable[[], object],
) -> None:
    """K1: a recording of two to five speakers is read, and answered with its speakers numbered
    and no names awaited once its naming has ended, whatever error the model's client raises as it
    is made, as it is asked or as its reply is read, or where its reply ends before it began."""
    recordings = stood_in(monkeypatch)
    with monkeypatch.context() as patched:
        patched.setattr(api.namer(), "model", client_doing(moment, do))
        read = imported(app, recordings.publish(app, talk))
        names = names_settled(app, read)
    assert names == talk.numbered(), (
        "K1: the speakers of a recording are not numbered where the model's client raises an "
        f"error {moment}: {names}"
    )


def is_document(told: dict[str, Any]) -> bool:
    try:
        Document.model_validate(told)
    except ValidationError:
        return False
    return True


@given(
    spoken=st.lists(st.none() | st.sampled_from(ENGINE_IDS[:4]), min_size=1, max_size=6),
    told=st.none() | st.sets(st.sampled_from(ENGINE_IDS[:4])),
)
def test_the_speakers_of_a_document_are_those_its_paragraphs_name(
    spoken: list[str | None], told: set[str] | None
) -> None:
    """K1: a document whose paragraphs up to four speakers or nobody speak is one with the speakers
    that its paragraphs name, whatever they go by, and none with any more or any fewer."""
    blocks: list[Block] = [
        Paragraph(text=f"Said {number}.", marks=[], places=[], speaker=speaker)
        for number, speaker in enumerate(spoken)
    ]
    document = document_of("item", "made-up/1", "0" * 64, "audio/mp4", blocks)
    named = {speaker for speaker in spoken if speaker is not None}
    speakers = named if told is None else told
    given_to = {speaker: {"name": f"Of {speaker}", "numbered": False} for speaker in speakers}
    kept = is_document(document.model_dump(mode="json") | {"speakers": given_to})
    assert kept == (speakers == named), (
        f"K1: a document whose paragraphs name {named} and whose speakers are {speakers} is "
        f"{'taken' if kept else 'refused'}"
    )


# K6: recordings in which nobody is told apart, or too many are.


@given(talk=talks(1, 1) | announced_talks(), way=st.sampled_from(Way))
@PROPERTY
def test_a_recording_of_one_speaker_has_no_speakers(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, way: Way
) -> None:
    """K6: a recording of one voice, or of one speaker and an announcer, however it comes, is
    answered without speakers, and without any awaited, and no block of it is spoken by one."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    view = document_view(app, imported(app, recordings.publish(app, talk, way)).item)
    spoken = [block["speaker"] for block in view["blocks"]]
    empty = {"names": {}, "numbers": {}, "awaited": False}
    assert (view["speakers"], set(spoken)) == (empty, {None}), (
        f"K6: a recording of one speaker has speakers: {view['speakers']} and {spoken}"
    )


@given(talk=talks(1, 1) | announced_talks(), engine_first=st.booleans(), way=st.sampled_from(Way))
@PROPERTY
def test_a_recording_of_one_speaker_is_the_same_document_as_without_the_engine(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk, engine_first: bool, way: Way
) -> None:
    """K6: a recording of one voice, or of one speaker and an announcer, however it comes, read
    with the engine and without it, in either order, is the same document, answered alike."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk, way)
    recordings.change(published, talk, has_engine=engine_first)
    read = imported(app, published)
    before = document_view(app, read.item)
    recordings.change(published, talk, has_engine=not engine_first)
    read_again(app, read.item)
    after = document_view(app, read.item)
    assert before == after, (
        "K6: a recording of one speaker is not the same document with the speaker engine as "
        f"without it: {before['id']} and {after['id']}"
    )


@given(talk=talks(1, 1) | announced_talks() | talks(6, 8))
@PROPERTY
def test_no_model_is_asked_to_name_one_speaker_or_six_and_more(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk
) -> None:
    """K6: no model is asked to name the speakers of a recording of one voice, of one speaker and
    an announcer, or of six to eight speakers."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    published = recordings.publish(app, talk)
    imported(app, published)
    namings_ended(app, recordings)
    assert namings_asked(app, published.title) == [], (
        f"K6: a model was asked to name the speakers of a recording of {len(talk.ids)} voices"
    )


@given(talk=talks(6, 8))
@PROPERTY
def test_a_recording_of_six_speakers_and_more_is_kept_with_numbers(
    app: App, monkeypatch: pytest.MonkeyPatch, talk: Talk
) -> None:
    """K6: a recording of six to eight speakers is answered with its speakers numbered in the
    order they first speak, and no names awaited."""
    recordings = stood_in(monkeypatch)
    app.model.reset(answering({}))
    read = imported(app, recordings.publish(app, talk))
    view = speakers_view(app, read.document)
    numbered = {"names": talk.numbered(), "numbers": talk.numbers(), "awaited": False}
    assert view == numbered, (
        f"K6: a recording of {len(talk.ids)} speakers is not kept with numbers: {view}"
    )
