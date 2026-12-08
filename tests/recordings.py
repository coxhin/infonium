import math
from bisect import bisect_right
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from enum import StrEnum
from itertools import count, cycle, groupby, islice, pairwise
from pathlib import Path
from uuid import uuid4

import pytest
from hypothesis import HealthCheck, Phase, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from infonium import intake, media, recording, speech
from infonium.announcement import Announcement
from infonium.recording import AudioTrack
from infonium.speakers.turns import VoiceTurn
from infonium.transcript import Transcript, Utterance
from tests.service import SITE, App

# Recordings a test makes up, in which several people speak in turn, and the service reading them
# with the fetch of a media page, ffmpeg, the recogniser and the speaker engine stood in for.

# What a speaker whom nobody has named goes by, and the ids the engine tells voices by.
NUMBERED = "说话人 {number}"
ENGINE_IDS = tuple(f"speaker_{number}" for number in range(8))
# A media page's address, and what a sound's bytes begin with; each ends with what tells the
# recording from every other.
MEDIA_PAGE = "https://www.youtube.com/watch?v="
TOKEN_LENGTH = 11
SOUND_OPENING = b"\x00\x00\x00\x20ftypM4A "
SOUND_TYPE = "audio/mp4"
SOUND_FILE = "stand-in.m4a"
# Times are drawn in quarters of a second, which floating point holds exactly. A voice that holds
# the floor for 30 seconds is a speaker's, and every turn of one lasts so long, though each of its
# edges and those of the turns beside it were heard two seconds from where they are.
QUARTER = 0.25
LEAST_TURN, LONGEST_TURN = 144, 240
PAUSES = (0, 1, 4, 12)
MOST_CUTS = 3
# An announcer's voice holds the floor for no more than so many quarters of a second in all,
# beside a speaker who has it in at least so many turns: for less than a tenth of what is spoken.
ANNOUNCED_QUARTERS = 40
FEWEST_TURNS_ANNOUNCED = 4
VOCABULARY = ("harbour", "ledger", "window", "valley", "ferry", "港口的账簿", "渡船", "帳簿")
# So many words of these are said in a turn, over and over, each with a number no other has.
WORDS_OF_A_TURN = 30
# People no word of whose names is said of anything else, or is part of another's name.
PEOPLE = ("Ann Lee", "Boris Vale", "Celia Marsh", "Dana Whitlock", "Edgar Quill", "王小明")
# An example that fails may fail by a wait in vain, which takes half a minute, so none is shrunk;
# and drawing a recording of many turns takes a busy machine long.
PROPERTY = settings(
    max_examples=20,
    phases=(Phase.explicit, Phase.reuse, Phase.generate),
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
FEW_EXAMPLES = settings(PROPERTY, max_examples=8)


class Turn(BaseModel):
    # A stretch in which one voice holds the floor alone.
    voice: int
    start: float
    end: float


class Caption(BaseModel):
    # What one voice says in a stretch of its turn, in words no other caption has.
    voice: int
    moment: float
    duration: float
    text: str


class Talk(BaseModel):
    # A recording: what is said in it and by which of its voices, and how the engine hears it,
    # which tells each voice by an id.
    turns: list[Turn]
    captions: list[Caption]
    ids: list[str]

    def speaking(self) -> list[str]:
        # The ids of the voices, in the order they first speak.
        return [self.ids[voice] for voice in dict.fromkeys(said.voice for said in self.captions)]

    def numbers(self) -> dict[str, int]:
        # The number each voice goes by until it is named, in the order they first speak.
        return {speaker: number for number, speaker in enumerate(self.speaking(), start=1)}

    def numbered(self) -> dict[str, str]:
        return {
            speaker: NUMBERED.format(number=number) for speaker, number in self.numbers().items()
        }

    def transcript(self) -> Transcript:
        return Transcript(
            utterances=[
                Utterance(text=said.text, moment=said.moment, duration=said.duration)
                for said in self.captions
            ]
        )

    def recognised(self, changes: Sequence[float]) -> Transcript:
        # What a recogniser hears where it is told the moments at which the speakers change: all
        # that is said between two of them as one utterance.
        utterances: list[Utterance] = []
        for _, between in groupby(self.captions, lambda said: bisect_right(changes, said.moment)):
            heard = list(between)
            over = heard[-1].moment + heard[-1].duration
            utterances.append(
                Utterance(
                    text=" ".join(said.text for said in heard),
                    moment=heard[0].moment,
                    duration=over - heard[0].moment,
                )
            )
        return Transcript(utterances=utterances)

    def report(self) -> list[VoiceTurn]:
        return [
            VoiceTurn(speaker=self.ids[turn.voice], start=turn.start, end=turn.end)
            for turn in self.turns
        ]

    def introducing(self, names: dict[int, str]) -> "Talk":
        # The same recording, in which each voice given a name gives it as its own as it first
        # speaks.
        introduced: list[Caption] = []
        for said in self.captions:
            is_first = said.voice not in {before.voice for before in introduced}
            if is_first and said.voice in names:
                own_name = introduction(names[said.voice])
                said = said.model_copy(update={"text": f"{own_name} {said.text}"})
            introduced.append(said)
        return self.model_copy(update={"captions": introduced})

    def heard_as(self, ids: list[str]) -> "Talk":
        return self.model_copy(update={"ids": ids})

    def later(self, seconds: float) -> "Talk":
        turns = [
            turn.model_copy(update={"start": turn.start + seconds, "end": turn.end + seconds})
            for turn in self.turns
        ]
        captions = [
            said.model_copy(update={"moment": said.moment + seconds}) for said in self.captions
        ]
        return self.model_copy(update={"turns": turns, "captions": captions})


def introduction(name: str) -> str:
    return f"I'm {name}." if name.isascii() else f"我是{name}。"


words_said = st.lists(st.sampled_from(VOCABULARY), min_size=1, max_size=6)


@st.composite
def captions_of(draw: st.DrawFn, turn: Turn, said: list[str]) -> list[Caption]:
    # What is said in a turn, evenly through it, cut in up to four captions that follow one another.
    quarters = round((turn.end - turn.start) / QUARTER)
    cuts = draw(st.sets(st.integers(1, quarters - 1), max_size=MOST_CUTS))
    places = {round(len(said) * cut / quarters): cut for cut in cuts}
    cut_at = {0: 0, len(said): quarters} | {
        place: cut for place, cut in places.items() if 0 < place < len(said)
    }
    return [
        Caption(
            voice=turn.voice,
            moment=turn.start + start * QUARTER,
            duration=(end - start) * QUARTER,
            text=" ".join(said[first:last]),
        )
        for (first, start), (last, end) in pairwise(sorted(cut_at.items()))
    ]


@st.composite
def captions_over(draw: st.DrawFn, turns: list[Turn]) -> list[Caption]:
    # What is said in each of the turns, as captions, none of which has the words of another.
    numbers = count(1)
    captions: list[Caption] = []
    for turn in turns:
        words = islice(cycle(draw(words_said)), WORDS_OF_A_TURN)
        said = [f"{word} {next(numbers):03}" for word in words]
        captions += draw(captions_of(turn, said))
    return captions


@st.composite
def turns_of(draw: st.DrawFn, order: list[int]) -> list[Turn]:
    # Turns of 36 to 60 seconds of the voices in the order given, a pause between them or none.
    turns: list[Turn] = []
    moment = 0
    for voice in order:
        start = moment + draw(st.sampled_from(PAUSES))
        moment = start + draw(st.integers(LEAST_TURN, LONGEST_TURN))
        turns.append(Turn(voice=voice, start=start * QUARTER, end=moment * QUARTER))
    return turns


@st.composite
def talks(draw: st.DrawFn, least: int, most: int) -> Talk:
    # Recordings of as many speakers, who speak in any order, each once or several times, and
    # whom the engine tells by any of its ids.
    voices = draw(st.integers(least, most))
    again = draw(st.lists(st.integers(0, voices - 1), max_size=3))
    turns = draw(turns_of(draw(st.permutations([*range(voices), *again]))))
    return Talk(
        turns=turns,
        captions=draw(captions_over(turns)),
        ids=draw(st.permutations(ENGINE_IDS))[:voices],
    )


@st.composite
def introduced_talks(draw: st.DrawFn, least: int, most: int) -> tuple[Talk, dict[str, str]]:
    # Recordings in which every speaker says their own name as they first speak, and the names,
    # by the ids of the engine's.
    talk = draw(talks(least, most))
    people = draw(st.permutations(PEOPLE))[: len(talk.ids)]
    return talk.introducing(dict(enumerate(people))), dict(zip(talk.ids, people, strict=True))


@st.composite
def long_talks(draw: st.DrawFn) -> Talk:
    # Recordings of two speakers who speak in turn 100 to 150 times, cut in captions of a second.
    turns = draw(turns_of([number % 2 for number in range(draw(st.integers(100, 150)))]))
    moments = [
        (turn.voice, moment)
        for turn in turns
        for moment in range(math.ceil(turn.start), math.floor(turn.end))
    ]
    captions = [
        Caption(voice=voice, moment=moment, duration=1, text=f"{VOCABULARY[number % 5]} {number}.")
        for number, (voice, moment) in enumerate(moments)
    ]
    return Talk(turns=turns, captions=captions, ids=draw(st.permutations(ENGINE_IDS))[:2])


@st.composite
def announced_talks(draw: st.DrawFn) -> Talk:
    # Recordings of one speaker and an announcer, whose voice is heard once to three times, for
    # less than 30 seconds and a tenth of the recording in all, and each of whose turns has one
    # caption.
    stretches = draw(st.integers(1, 3))
    turns = draw(st.integers(FEWEST_TURNS_ANNOUNCED, FEWEST_TURNS_ANNOUNCED + 2))
    spoken: list[Turn] = []
    moment = 0.0
    for turn in draw(turns_of(draw(st.permutations([0] * turns + [1] * stretches)))):
        announced = draw(st.integers(1, ANNOUNCED_QUARTERS // stretches)) * QUARTER
        length = announced if turn.voice == 1 else turn.end - turn.start
        spoken.append(Turn(voice=turn.voice, start=moment, end=moment + length))
        moment += length
    captions = [
        Caption(
            voice=turn.voice,
            moment=turn.start,
            duration=turn.end - turn.start,
            text=f"{' '.join(draw(words_said))} {number}.",
        )
        for number, turn in enumerate(spoken, start=1)
    ]
    return Talk(turns=spoken, captions=captions, ids=draw(st.permutations(ENGINE_IDS))[:2])


# A recording of two speakers whom nobody introduces.
WITNESS = Talk(
    turns=[Turn(voice=0, start=0, end=40), Turn(voice=1, start=40, end=80)],
    captions=[
        Caption(voice=0, moment=0, duration=40, text="The ferry left late."),
        Caption(voice=1, moment=40, duration=40, text="The ledger says so."),
    ],
    ids=list(ENGINE_IDS[:2]),
)


class Way(StrEnum):
    # How a recording comes to the library, and where its words are from.
    CAPTIONED = "a media page with captions"
    UNCAPTIONED = "a media page without captions"
    FILE = "a file of sound"


class Published(BaseModel):
    # A recording at an address: what it goes by, how it comes, what it holds now, and whether
    # the speaker engine is there to hear it.
    address: str
    title: str
    way: Way
    talk: Talk
    has_engine: bool = True


class Recordings:
    # The recordings a test published, each by what its address and its sound end with.
    def __init__(self) -> None:
        self.published: dict[str, Published] = {}

    def publish(self, app: App, talk: Talk, way: Way = Way.CAPTIONED) -> Published:
        # A recording at an address of its own, that goes by a title of its own: a page's, or,
        # as a file of sound that has none, the last name of its address.
        token = uuid4().hex[:TOKEN_LENGTH]
        address = f"{SITE}/page/{token}" if way is Way.FILE else f"{MEDIA_PAGE}{token}"
        app.site.pages[token] = SOUND_OPENING + token.encode()
        self.published[token] = Published(address=address, title=token, way=way, talk=talk)
        return self.published[token]

    def change(self, published: Published, talk: Talk, has_engine: bool = True) -> None:
        # The recording as it is read from now on.
        published.talk, published.has_engine = talk, has_engine

    def of(self, audio: AudioTrack) -> Published:
        return self.published[audio.file.read_bytes().removeprefix(SOUND_OPENING).decode()]

    def fetch_media(self, url: str, directory: Path) -> media.FetchedMedia:
        token = url.removeprefix(MEDIA_PAGE)
        published = self.published[token]
        announcement = Announcement(title=published.title, channel="", description="")
        audio = sound_in(directory, token)
        if published.way is Way.UNCAPTIONED:
            return media.UncaptionedMedia(announcement=announcement, audio=audio)
        return media.CaptionedMedia(
            announcement=announcement, audio=audio, transcript=published.talk.transcript()
        )

    def heard_turns(self, audio: AudioTrack, engine: Path) -> list[VoiceTurn]:
        published = self.of(audio)
        return published.talk.report() if published.has_engine else []

    def transcribe(
        self, audio: AudioTrack, recogniser: speech.Recogniser, changes: Sequence[float]
    ) -> Transcript:
        return self.of(audio).talk.recognised(changes)

    def audio_track(self, file: Path, directory: Path) -> AudioTrack:
        return sound_in(directory, file.read_bytes().removeprefix(SOUND_OPENING).decode())


def sound_in(directory: Path, token: str) -> AudioTrack:
    file = directory / SOUND_FILE
    file.write_bytes(SOUND_OPENING + token.encode())
    return AudioTrack(file=file, media_type=SOUND_TYPE)


@contextmanager
def kept_as_heard(audio: AudioTrack, directory: Path) -> Iterator[recording.Keeping]:
    # The sound of a recording kept as it is heard, with nothing to code.
    yield recording.Keeping(audio, None)


def stood_in(monkeypatch: pytest.MonkeyPatch) -> Recordings:
    # The service of the test reads the recordings published in what this gives.
    recordings = Recordings()
    monkeypatch.setattr(media, "fetch_media", recordings.fetch_media)
    monkeypatch.setattr(intake, "heard_turns", recordings.heard_turns)
    monkeypatch.setattr(speech, "transcribe", recordings.transcribe)
    monkeypatch.setattr(recording, "audio_track", recordings.audio_track)
    monkeypatch.setattr(recording, "kept_meanwhile", kept_as_heard)
    monkeypatch.setattr(recording, "own_title", lambda file: "")
    return recordings
