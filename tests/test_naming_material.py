from random import Random

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from infonium.announcement import Announcement
from infonium.document import Paragraph, Speaker, document_of
from infonium.speakers.names import NamingMaterial, may_be_named, naming_material
from infonium.transcript import Utterance
from tests.voices import VOICES

# The judgments of N8 and N9: whether the speakers of a document may be named, and what a model is
# given to name them from.
MOST_CHARACTERS = 22_000
WORDS = ("river", "ledger", "harbour", "window", "morning", "letter", "valley", "and", "so", "was")


# N8: documents whose speakers may be named.


@given(
    numbered=st.lists(st.booleans(), max_size=len(VOICES)),
    unspoken=st.integers(1, 3),
    first=st.permutations(VOICES),
)
@example(numbered=[True] * 5, unspoken=1, first=list(VOICES))
@example(numbered=[True] * 6, unspoken=1, first=list(VOICES))
@example(numbered=[True] * 2, unspoken=1, first=list(VOICES))
def test_a_document_of_two_to_five_speakers_may_be_named_while_one_is_numbered(
    numbered: list[bool], unspoken: int, first: list[str]
) -> None:
    speakers = first[: len(numbered)]
    blocks = [
        Paragraph(text=f"Said by {speaker}.", marks=[], speaker=speaker)
        for speaker in [*speakers, *[None] * unspoken]
    ]
    document = document_of("item", "captions/1", "snapshot", "audio/mp4", list(blocks))
    named = {
        speaker: Speaker(name=f"Name of {speaker}", numbered=by_number)
        for speaker, by_number in zip(speakers, numbered, strict=True)
    }
    expected = 2 <= len(numbered) <= 5 and any(numbered)
    assert may_be_named(document.model_copy(update={"speakers": named})) == expected, (
        f"N8: a document with speakers that go by numbers, {numbered}, "
        f"{'may not' if expected else 'may'} be named"
    )


# N9: what a model is given to name them from.


class Recording(BaseModel):
    # What is said in a recording, and what announces it.
    utterances: list[Utterance]
    announcement: Announcement

    def words(self) -> list[tuple[str | None, str]]:
        # Every word that is said, with the voice that says it.
        return [
            (spoken.speaker, word) for spoken in self.utterances for word in spoken.text.split()
        ]

    def material(self) -> NamingMaterial:
        return naming_material(self.utterances, self.announcement)


def excerpted(material: NamingMaterial) -> list[list[tuple[str | None, str]]]:
    # Every word of each excerpt, with the voice it is given to.
    return [
        [(turn.speaker, word) for turn in excerpt for word in turn.said.split()]
        for excerpt in material.excerpts
    ]


# Names of two capitalised words, by which a person may be announced and called.
names = st.one_of(
    st.sampled_from(["Ann Lee", "Zoë Ørsted", "Łukasz Żak", "Анна Орлова", "Boris O'Brien"]),
    st.from_regex(r"[A-Z][a-z]{2,8} [A-Z][a-z]{2,8}", fullmatch=True),
)
ANNOUNCED_AS = (
    "A talk with {name} about rivers",
    "{name}: the ledger",
    "On rivers. With {name}.",
    "The River, with {name} and others",
    "{name}",
)


@st.composite
def recordings(
    draw: st.DrawFn, counts: st.SearchStrategy[int], most_words: int, called: list[str]
) -> Recording:
    # A recording of so many utterances of up to so many words, of two to four voices and one that
    # is nobody's, and an announcement that names people. One utterance in two to thirty names one
    # of those that are called by name.
    chance = Random(draw(st.integers(0, 2**32)))
    count, every = draw(counts), draw(st.sampled_from([2, 5, 30]))
    voices = [*VOICES[: draw(st.integers(2, 4))], None]
    utterances: list[Utterance] = []
    for number in range(count):
        words = [
            f"{chance.choice(WORDS)}{number}x{place}"
            for place in range(chance.randint(1, most_words))
        ]
        if called and chance.randrange(every) == 0:
            words.insert(chance.randrange(len(words) + 1), f"{chance.choice(called)},")
        utterances.append(
            Utterance(
                text=" ".join(words), moment=number, duration=1, speaker=chance.choice(voices)
            )
        )
    told = [draw(st.sampled_from(ANNOUNCED_AS)).format(name=name) for name in [*called, "Olga"]]
    announcement = Announcement(
        title=told[0], channel=" ".join(told[1:]), description=draw(st.text(max_size=20))
    )
    return Recording(utterances=utterances, announcement=announcement)


any_recording = st.lists(names, max_size=3).flatmap(
    lambda called: st.one_of(
        recordings(st.integers(0, 60), 12, called),
        recordings(st.integers(100, 500), 25, called),
        recordings(st.integers(1, 60), 300, called),
    )
)


@pytest.mark.parametrize(
    ("counts", "most_words"),
    [
        (st.integers(0, 60), 12),
        (st.integers(100, 500), 25),
        (st.integers(1, 60), 300),
        (st.integers(1, 3), 12_000),
        (st.integers(1_500, 2_500), 2),
    ],
    ids=["few", "many", "long", "very long", "very many and short"],
)
@given(data=st.data(), called=st.lists(names, max_size=3))
@settings(max_examples=20)
def test_the_excerpts_hold_at_most_22000_characters(
    data: st.DataObject, called: list[str], counts: st.SearchStrategy[int], most_words: int
) -> None:
    recording = data.draw(recordings(counts, most_words, called))
    excerpts = recording.material().excerpts
    held = sum(len(turn.said) for excerpt in excerpts for turn in excerpt)
    assert held <= MOST_CHARACTERS, (
        f"N9: the excerpts of a recording of {len(recording.utterances)} utterances hold {held} "
        f"characters, of {len(recording.words())} words"
    )


@given(recording=any_recording.filter(lambda recording: recording.utterances))
def test_the_first_utterances_are_among_the_excerpts(recording: Recording) -> None:
    opening = recording.model_copy(update={"utterances": recording.utterances[:5]}).words()
    first = excerpted(recording.material())[0][: len(opening)]
    assert first == opening, (
        f"N9: the excerpts of a recording do not begin with its first utterances, but with {first}"
    )


@given(recording=recordings(st.integers(1, 500), 12, []))
def test_the_last_utterances_are_among_the_excerpts(recording: Recording) -> None:
    closing = recording.model_copy(update={"utterances": recording.utterances[-5:]}).words()
    last = excerpted(recording.material())[-1][-len(closing) :]
    assert last == closing, (
        f"N9: the excerpts of a recording do not end with its last utterances, but with {last}"
    )


@given(recording=any_recording)
def test_the_words_of_an_excerpt_are_as_they_were_said_and_by_whom_in_order(
    recording: Recording,
) -> None:
    said = recording.words()
    at = 0
    for excerpt in excerpted(recording.material()):
        assert excerpt, "N9: an excerpt of a recording holds no words"
        found = [
            place
            for place in range(at, len(said) - len(excerpt) + 1)
            if said[place] == excerpt[0] and said[place : place + len(excerpt)] == excerpt
        ]
        assert found, (
            "N9: the words of an excerpt are not said one after another, by those it gives them "
            f"to, after those of the excerpt before it: {excerpt[:20]}"
        )
        at = found[0] + len(excerpt)


@given(recording=any_recording)
def test_the_texts_that_announce_the_recording_are_given(recording: Recording) -> None:
    material = recording.material()
    told = {
        "title": material.title,
        "channel": material.channel,
        "description": material.description,
    }
    assert told == recording.announcement.model_dump(), (
        f"N9: a recording announced with {recording.announcement} is given with {told}"
    )


CALLS = (
    "What do you think, {name}?",
    "Thanks, {name}.",
    "Well, {name}, that is so.",
    "{name}, go on.",
)


@given(
    data=st.data(),
    name=names,
    recording=st.sampled_from([["Ruth Adler"], ["Ruth Adler", "Ivan Petrov"], []]).flatmap(
        lambda others: recordings(st.integers(150, 500), 25, others)
    ),
)
def test_where_an_announced_person_is_called_by_name_the_place_is_excerpted(
    data: st.DataObject, name: str, recording: Recording
) -> None:
    middle = data.draw(st.integers(len(recording.utterances) // 3, len(recording.utterances) // 2))
    called = recording.utterances[middle]
    call = data.draw(st.sampled_from(CALLS)).format(name=name)
    utterances = [*recording.utterances]
    utterances[middle] = called.model_copy(update={"text": f"{called.text} {call}"})
    text = data.draw(st.sampled_from(["title", "channel", "description"]))
    announced = data.draw(st.sampled_from(ANNOUNCED_AS)).format(name=name)
    calling = Recording(
        utterances=utterances,
        announcement=recording.announcement.model_copy(update={text: announced}),
    )
    words = [word for _, word in excerpted_words(calling.material())]
    around = utterances[middle - 2 : middle + 3]
    expected = [word for spoken in around for word in spoken.text.split()]
    assert any(words[at : at + len(expected)] == expected for at in range(len(words))), (
        f"N9: {name}, whom {text} {announced!r} announces, is called by name in the utterance "
        f"{middle} of {len(utterances)}, and the place, with the two utterances before it and "
        "after it, is not excerpted"
    )


def excerpted_words(material: NamingMaterial) -> list[tuple[str | None, str]]:
    return [word for excerpt in excerpted(material) for word in excerpt]
