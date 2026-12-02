from collections import Counter
from itertools import count, cycle, islice, pairwise, product, zip_longest
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from infonium.document import Block, Document, Paragraph, TimePlace, document_of
from infonium.speakers.carrying import same_speakers
from tests.recordings import ENGINE_IDS, QUARTER, Talk

# The judgments of the rule by which a speaker of one document of a recording is taken for one of
# another, for K5: by what they say.

# So many words in a row tell a place in a recording.
ROW = 4
# Words, which have no case; those of a script written without spaces are its characters.
LATIN = ("harbour", "ledger", "valley", "été", "я", "007", "3")
UNSPACED = tuple("港口的账簿渡")
NUMBERS = tuple(map(str, range(100, 130)))
# What stands between two words: marks and spaces, and beside a character of a script written
# without spaces nothing at all, perhaps.
GAPS = (" ", ", ", ". ", " \N{EM DASH} ", "  ", "! ")
UNSPACED_GAPS = (*GAPS, "", "\N{FULLWIDTH COMMA}", "\N{IDEOGRAPHIC FULL STOP}")
SPEAKERS = ENGINE_IDS[:4]
# The most that a place of a text lasts and that the next one begins after it, in quarters of a
# second, and the latest that a recording begins.
LONGEST, LATEST = 40, 2400
# A recording in which enough is said: so many words by one speaker or nobody after another, in
# which one word of ten is heard otherwise, at most.
FEWEST_WORDS, MOST_WORDS = 30, 60
HEARD_OTHERWISE = 10

# Each word that is said in a recording, in order, with who says it, nobody or one of the speakers.
type Words = list[tuple[str, str | None]]


class Run(BaseModel):
    # Words that one speaker or nobody says one after another.
    speaker: str | None
    words: list[str]


def words_said(reading: list[Run]) -> Words:
    return [(word, run.speaker) for run in reading for word in run.words]


def rows_of(words: Words) -> dict[tuple[str, ...], str]:
    # The rows of words that one speaker says and that stand once in the recording, each with the
    # speaker.
    rows = [words[first : first + ROW] for first in range(len(words) - ROW + 1)]
    times = Counter(tuple(word for word, _ in row) for row in rows)
    found: dict[tuple[str, ...], str] = {}
    for row in rows:
        said = tuple(word for word, _ in row)
        [speaker, *others] = {speaker for _, speaker in row}
        if times[said] == 1 and not others and speaker is not None:
            found[said] = speaker
    return found


def who_is_the_same(earlier: Words, later: Words) -> dict[str, str]:
    # The speakers of one reading, each with the speaker of another who is the same: of the rows of
    # words that each reading holds once, the two have more in common than either has with anyone
    # else, and more than half of those the earlier one says.
    before, after = rows_of(earlier), rows_of(later)

    def common(one: str, other: str) -> int:
        return sum(before[row] == one and after.get(row) == other for row in before)

    speaking = set(before.values()), set(after.values())
    return {
        one: other
        for one, other in product(*speaking)
        if 2 * common(one, other) > sum(speaker == one for speaker in before.values())
        and all(common(one, other) > common(one, third) for third in speaking[1] - {other})
        and all(common(one, other) > common(third, other) for third in speaking[0] - {one})
    }


def said_by(talk: Talk) -> Words:
    # What is said in a recording, word by word, and by whom: each character of a word of a script
    # written without spaces is a word.
    return [
        (word, talk.ids[said.voice])
        for said in talk.captions
        for spaced in said.text.split()
        for word in ([spaced] if spaced.isascii() else spaced)
    ]


def same_voices(earlier: Talk, later: Talk) -> dict[str, str]:
    return who_is_the_same(said_by(earlier), said_by(later))


# Documents in which these words are said.


@st.composite
def cut_up(draw: st.DrawFn, words: list[str]) -> list[list[str]]:
    # Words cut in up to three parts, each of which holds any number of them.
    cuts = draw(st.lists(st.integers(0, len(words)), max_size=2))
    return [words[first:last] for first, last in pairwise([0, *sorted(cuts), len(words)])]


@st.composite
def spelled(draw: st.DrawFn, words: list[str]) -> str:
    # A text that holds these words, each in either case, with any marks between them.
    text = "" if words else draw(st.sampled_from(("\N{HORIZONTAL ELLIPSIS} ", "! ")))
    for word, following in zip_longest(words, words[1:]):
        unspaced = following and (word in UNSPACED or following in UNSPACED)
        text += draw(st.sampled_from((word, word.upper(), word.title())))
        text += draw(st.sampled_from(UNSPACED_GAPS if unspaced else GAPS))
    return text


@st.composite
def written(draw: st.DrawFn, reading: list[Run]) -> Document:
    # A document in which this is said: each run in blocks cut anywhere, each block in places cut
    # anywhere, which begin one after another at any times and may overlap, and a last block that
    # holds no words.
    blocks: list[Block] = []
    moment = draw(st.integers(0, LATEST))
    for run in [*reading, Run(speaker=None, words=[])]:
        for said in draw(cut_up(run.words)):
            text, places = "", []
            for part in draw(cut_up(said)):
                start = len(text)
                text += draw(spelled(part))
                places.append(
                    TimePlace(
                        start=start,
                        end=len(text),
                        moment=moment * QUARTER,
                        duration=draw(st.integers(0, LONGEST)) * QUARTER,
                    )
                )
                moment += draw(st.integers(0, LONGEST))
            blocks.append(Paragraph(text=text, marks=[], places=places, speaker=run.speaker))
    return document_of("item", "made-up/1", "0" * 64, "audio/mp4", blocks)


def assert_same(earlier: Document, later: Document, expected: dict[str, str]) -> None:
    found = same_speakers(earlier, later)
    assert found == expected, (
        "K5: the speakers of a document are not taken for those of another who say the same, with "
        "whom each has more of the rows of four words that each document holds once in common "
        "than either has with anyone else, and more than half of those the earlier one says, and "
        f"for no other: {found} for {expected}"
    )


# The rule, of any documents.


def runs_of(vocabulary: tuple[str, ...], lengths: tuple[int, ...]) -> st.SearchStrategy[Run]:
    return st.builds(
        Run,
        speaker=st.none() | st.sampled_from(SPEAKERS),
        words=st.sampled_from(lengths).flatmap(
            lambda length: st.lists(st.sampled_from(vocabulary), min_size=length, max_size=length)
        ),
    )


# The words of a recording are a few, so that rows of them may stand in it twice, or many, and so
# many one after another are one speaker's, or as many each time.
VOCABULARIES = ((*LATIN, *UNSPACED, *NUMBERS), NUMBERS, LATIN[:3], UNSPACED[:2])
LENGTHS = ((0, 3, 4, 5, 8, 14), (8,))
readings = st.builds(runs_of, st.sampled_from(VOCABULARIES), st.sampled_from(LENGTHS)).flatmap(
    lambda runs: st.lists(runs, max_size=8)
)
others = runs_of((*LATIN, *NUMBERS), LENGTHS[0])


@st.composite
def other_readings(draw: st.DrawFn, reading: list[Run]) -> list[Run]:
    # Another reading of the same recording: what each speaker says is heard as one speaker's, the
    # same for several perhaps, and, where the two differ in more, as another's or nobody's from
    # some word on, some words are left out, and some come in between.
    heard_as = {speaker: draw(st.sampled_from(SPEAKERS)) for speaker in SPEAKERS}
    heard = [Run(speaker=run.speaker and heard_as[run.speaker], words=run.words) for run in reading]
    if draw(st.booleans()):
        return heard
    changed: list[Run] = []
    for run in heard:
        cut = draw(st.just(len(run.words)) | st.integers(0, len(run.words)))
        otherwise = draw(st.none() | st.sampled_from(SPEAKERS))
        for speaker, part in ((run.speaker, run.words[:cut]), (otherwise, run.words[cut:])):
            said = [word for word in part if draw(st.integers(0, 19)) < 19]
            changed.append(Run(speaker=speaker, words=said))
        changed += draw(st.lists(others, max_size=1))
    return changed


@given(reading=readings, data=st.data())
@settings(max_examples=300)
def test_the_same_speaker_is_who_says_most_of_the_same_rows_of_words_and_no_other(
    reading: list[Run], data: Any
) -> None:
    """K5: of two documents of a recording, in which up to four speakers or nobody say words one
    after another, in either case, with any marks between them, in places and blocks cut anywhere
    and at any times, a speaker of the earlier one is the same as one of the later where, of the
    rows of four words that each document holds once and one speaker says, the two have more in
    common than either has with anyone else, and more than half of those the earlier one says, and
    only there. A word is one of a script with spaces, or a character of one without."""
    other = data.draw(other_readings(reading) | readings)
    earlier, later = data.draw(written(reading)), data.draw(written(other))
    same = who_is_the_same(words_said(reading), words_said(other))
    if earlier.id == later.id:
        same = {speaker: speaker for speaker in earlier.speakers}
    assert_same(earlier, later, same)


@given(reading=readings, data=st.data())
def test_every_speaker_of_a_document_is_the_same_in_that_document(
    reading: list[Run], data: Any
) -> None:
    """K5: every speaker of a document, however little they say and whoever else says it, is the
    same as themselves where the recording is read into that document again."""
    document = data.draw(written(reading))
    assert_same(document, document, {speaker: speaker for speaker in document.speakers})


# What it is to hold of recordings in which every speaker says enough.


@st.composite
def recordings_of(draw: st.DrawFn, first_number: int) -> list[Run]:
    # A recording in which two to eight speakers or nobody say 30 words and more one after another,
    # every other one of which is a number that is said once in it.
    numbers = count(first_number)
    speaking = draw(st.permutations(ENGINE_IDS))[: draw(st.integers(2, 8))]
    again = draw(st.lists(st.sampled_from([*speaking, None]), max_size=4))
    reading: list[Run] = []
    for speaker in draw(st.permutations([*speaking, *again])):
        words = draw(st.lists(st.sampled_from((*LATIN, *UNSPACED)), min_size=1, max_size=6))
        pairs = draw(st.integers(FEWEST_WORDS // 2, MOST_WORDS // 2))
        said = [(word, str(next(numbers))) for word in islice(cycle(words), pairs)]
        reading.append(Run(speaker=speaker, words=[word for pair in said for word in pair]))
    return reading


@st.composite
def heard_otherwise(draw: st.DrawFn, words: list[str]) -> list[str]:
    # The same words, up to one in ten of which are heard as other words, as none or as two.
    places = st.integers(0, len(words) - 1)
    changed = draw(st.sets(places, max_size=len(words) // HEARD_OTHERWISE))
    heard = st.sampled_from(([], ["misheard"], ["mis", "heard"]))
    return [
        each
        for place, word in enumerate(words)
        for each in (draw(heard) if place in changed else [word])
    ]


@given(reading=recordings_of(1000), data=st.data())
@settings(max_examples=50)
def test_every_speaker_is_the_same_where_a_recording_is_shifted_cut_and_heard_otherwise(
    reading: list[Run], data: Any
) -> None:
    """K5: every one of two to eight speakers who say 30 words and more each time they speak is the
    same where the recording is read again: told by another of the engine's ids, with other words
    before it and after it, all of it at any other time, cut otherwise, the captions overlapping,
    and up to one word in ten of what is said each time heard otherwise."""
    ids = dict(zip(ENGINE_IDS, data.draw(st.permutations(ENGINE_IDS)), strict=True))
    advertised = others.map(lambda run: run.model_copy(update={"speaker": None}))
    anew = [
        data.draw(advertised),
        *(
            Run(
                speaker=run.speaker and ids[run.speaker],
                words=data.draw(heard_otherwise(run.words)),
            )
            for run in reading
        ),
        data.draw(advertised),
    ]
    earlier, later = data.draw(written(reading)), data.draw(written(anew))
    assert_same(earlier, later, {speaker: ids[speaker] for speaker in earlier.speakers})


@given(first=recordings_of(1000), second=recordings_of(2000), data=st.data())
@settings(max_examples=20)
def test_nobody_is_the_same_in_two_recordings_of_other_words(
    first: list[Run], second: list[Run], data: Any
) -> None:
    """K5: nobody of two to eight speakers is the same as one of two to eight of another recording,
    in which the same words are said in other rows."""
    assert_same(data.draw(written(first)), data.draw(written(second)), {})
