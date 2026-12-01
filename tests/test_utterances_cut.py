from collections import Counter
from collections.abc import Sequence
from unicodedata import category

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from infonium.speakers.turns import SpeakerTurn
from infonium.transcript import Transcript
from tests.voices import (
    HAN,
    TICKS,
    Place,
    Script,
    Shared,
    Word,
    Written,
    cut_of,
    cuts,
    marked,
    marks_alone,
    scripts,
    shared,
    short_words,
    speaker_turns,
    texts,
    transcripts,
    written,
)

# The judgments of A3 and A4: where an utterance that speakers share is cut between them.

# How much further from a change of speakers than another a place may be that is as near, in
# characters: a place may be told by the mark before it or by the word after it.
NEARNESS = 2
# The least that counts of an utterance, and the most that does not, about the 0.35 seconds that
# tell them apart, in ticks.
COUNTING = 6
NEGLIGIBLE = 5


# A3: utterances that speakers share.


@st.composite
def said_of(draw: st.DrawFn, places: Sequence[Place | None]) -> Written:
    # Short words in either script, each before a place of the kind given, or of any.
    script = draw(scripts)
    words = [
        draw(marked(script, short_words(script), *([place] if place else Place)))
        for place in places
    ]
    return written(words, script)


@st.composite
def shared_by_two(draw: st.DrawFn) -> Shared:
    # An utterance of eight to forty short words, with any marks, in which the floor passes where
    # each of two speakers has more than 0.35 seconds of it, with silence between them or none.
    said = draw(said_of([None] * draw(st.integers(8, 40))))
    assume(len(said.text) >= 2 * COUNTING)
    change = draw(st.integers(COUNTING, len(said.text) - COUNTING))
    return draw(shared(said, [change], draw(st.integers(0, min(change - COUNTING, 4)))))


@st.composite
def shared_by_turns(draw: st.DrawFn) -> Shared:
    # An utterance of fifty to seventy short words without marks, in which the floor passes one to
    # three times between two speakers, every time after a dozen characters or more.
    said = draw(said_of([Place.WORDS] * draw(st.integers(50, 70))))
    changes = [draw(st.integers(12, 18))]
    for _ in range(draw(st.integers(0, 2))):
        changes.append(changes[-1] + draw(st.integers(12, 18)))
    assume(changes[-1] + 12 <= len(said.text))
    return draw(shared(said, changes, draw(st.integers(0, 4))))


@st.composite
def shared_slowly(draw: st.DrawFn) -> Shared:
    # An utterance of two to six short words, half a second or more to a character, in which the
    # floor passes between any two of the words.
    said = draw(said_of([Place.WORDS] * draw(st.integers(2, 6))))
    change = draw(st.sampled_from(said.places[Place.WORDS]))
    return draw(shared(said, [change], paces=st.integers(8, 16)))


shared_anyhow = st.one_of(shared_by_two(), shared_by_turns(), shared_slowly())


@given(spoken=shared_anyhow)
def test_an_utterance_that_speakers_share_is_cut_between_them_in_the_order_of_their_turns(
    spoken: Shared,
) -> None:
    found = [piece.speaker for piece in cut_of(spoken).pieces]
    expected = [turn.speaker for turn in spoken.sharing]
    assert found == expected, (
        f"A3: {spoken.said.text!r}, which {expected} share, each for over 0.35 seconds of it, the "
        f"speakers changing at the characters {spoken.changes}, is given to {found}"
    )


@given(spoken=shared_anyhow)
def test_a_later_piece_begins_when_its_speaker_takes_the_floor(spoken: Shared) -> None:
    found = [piece.moment for piece in cut_of(spoken).pieces[1:]]
    expected = [turn.start for turn in spoken.sharing[1:]]
    assert found == expected, (
        f"A3: the pieces of a shared utterance after the first begin at {found} s, where their "
        f"speakers take the floor at {expected} s"
    )


@given(spoken=shared_anyhow)
def test_an_utterance_is_cut_only_after_a_sentence_or_a_clause_or_between_two_words(
    spoken: Shared,
) -> None:
    places = {at for places in spoken.said.places.values() for at in places}
    elsewhere = [at for at in cut_of(spoken).begins[1:] if at not in places]
    assert not elsewhere, (
        f"A3: {spoken.said.text!r} is cut at the characters {elsewhere}, where neither a sentence "
        "nor a clause ends, and which is not between two words"
    )


@st.composite
def changing_among(draw: st.DrawFn, place: Place) -> Shared:
    # An utterance with a dozen places or more of the kind given, one to three short words apart,
    # and no better ones, whose speakers change in its middle half.
    words_between = draw(st.lists(st.integers(0, 2), min_size=12, max_size=18))
    said = draw(said_of([kind for n in words_between for kind in [*[Place.WORDS] * n, place]]))
    quarter = max(len(said.text) // 4, COUNTING)
    assume(len(said.text) >= 2 * quarter)
    return draw(shared(said, [draw(st.integers(quarter, len(said.text) - quarter))]))


@pytest.mark.parametrize("place", list(Place))
@given(data=st.data())
def test_of_the_places_of_one_kind_the_one_nearest_to_the_change_is_taken(
    data: st.DataObject, place: Place
) -> None:
    spoken = data.draw(changing_among(place))
    [change] = spoken.changes
    [_, taken] = cut_of(spoken).begins
    nearest = min(spoken.said.places[place], key=lambda at: abs(at - change))
    assert abs(taken - change) <= abs(nearest - change) + NEARNESS, (
        f"A3: {spoken.said.text!r}, in which the speakers change at the character {change}, is cut "
        f"at {taken}, where the nearest place {place} is {nearest}"
    )


# Where of sixty words the one before the better place is, and the one before the change.
beside = st.integers(20, 40).flatmap(lambda at: st.sampled_from([[at, at - 1], [at, at + 1]]))
far = st.tuples(st.integers(5, 14), st.integers(45, 54)).flatmap(st.permutations)


@st.composite
def with_one_better_place(
    draw: st.DrawFn, better: Place, worse: Place, words: st.SearchStrategy[list[int]]
) -> Shared:
    # An utterance of sixty short words, of whose places one is better than all others, and whose
    # speakers change at another place.
    best, changing = draw(words)
    said = draw(said_of([better if number == best else worse for number in range(60)]))
    places = sorted([*said.places[better], *said.places[worse]])
    return draw(shared(said, [places[changing]]))


@pytest.mark.parametrize(
    ("better", "worse"),
    [
        (Place.SENTENCE, Place.CLAUSE),
        (Place.SENTENCE, Place.WORDS),
        (Place.CLAUSE, Place.WORDS),
    ],
)
@given(data=st.data())
def test_of_two_near_places_the_better_is_taken(
    data: st.DataObject, better: Place, worse: Place
) -> None:
    spoken = data.draw(with_one_better_place(better, worse, beside))
    taken = cut_of(spoken).begins[1:]
    assert taken == spoken.said.places[better], (
        f"A3: {spoken.said.text!r}, in which the speakers change at the character "
        f"{spoken.changes}, is cut at {taken}, {worse}, and not at the place beside it, "
        f"{spoken.said.places[better]}, {better}"
    )


@pytest.mark.parametrize("better", [Place.SENTENCE, Place.CLAUSE])
@given(data=st.data())
def test_a_better_place_that_is_far_from_the_change_is_not_taken(
    data: st.DataObject, better: Place
) -> None:
    spoken = data.draw(with_one_better_place(better, Place.WORDS, far))
    [best], [change] = spoken.said.places[better], spoken.changes
    assume(2 * abs(best - change) >= len(spoken.said.text))
    taken = cut_of(spoken).begins[1:]
    assert taken != [best], (
        f"A3: {spoken.said.text!r}, in which the speakers change at the character {change}, is "
        f"cut {better}, at {best}, half of the utterance or more from there"
    )


@st.composite
def hardly_shared(draw: st.DrawFn) -> tuple[Shared, SpeakerTurn]:
    # An utterance of which one of two speakers has 0.35 seconds or less, and the other's turn.
    said = draw(said_of([None] * draw(st.integers(12, 40))))
    spoken = draw(shared(said, [len(said.text) // 2]))
    first, second = spoken.sharing
    share = draw(st.integers(1, NEGLIGIBLE)) / TICKS
    whole = spoken.transcript.utterances[spoken.number]
    ends = whole.moment + whole.duration
    keeper, at = draw(st.sampled_from([(first, ends - share), (second, whole.moment + share)]))
    place = spoken.turns.index(first)
    spoken.turns[place : place + 2] = [
        first.model_copy(update={"end": at}),
        second.model_copy(update={"start": at}),
    ]
    return spoken, keeper


@given(spoken=hardly_shared())
def test_an_utterance_of_which_a_speaker_has_no_good_part_is_the_others_uncut(
    spoken: tuple[Shared, SpeakerTurn],
) -> None:
    said, keeper = spoken
    cut = cut_of(said)
    assert cut.pieces == [cut.whole.model_copy(update={"speaker": keeper.speaker})], (
        "A3: an utterance of which one speaker has 0.35 seconds or less is not the other's, uncut: "
        f"{cut.pieces}"
    )


def whole_to_who_speaks_most(spoken: Shared) -> None:
    held = Counter[str | None]()
    cut = cut_of(spoken)
    for turn in spoken.sharing:
        start = max(turn.start, cut.whole.moment)
        end = min(turn.end, cut.whole.moment + cut.whole.duration)
        held[turn.speaker] += round((end - start) * TICKS)
    [(most, longest), (_, less), *_] = held.most_common()
    assume(longest > less)
    assert cut.pieces == [cut.whole.model_copy(update={"speaker": most})], (
        f"A3: {spoken.said.text!r}, which cannot be cut near the change at the character "
        f"{spoken.changes}, is not given whole to {most}, who speaks most of it, {held}: "
        f"{cut.pieces}"
    )


def one_word(least: int, most: int) -> st.SearchStrategy[str]:
    return st.text(st.sampled_from("abcdefghijklmnopqrstuvwxyz"), min_size=least, max_size=most)


@given(data=st.data(), word=one_word(14, 60))
def test_an_utterance_of_one_word_is_whole_the_ones_who_speaks_most_of_it(
    data: st.DataObject, word: str
) -> None:
    said = written([Word(text=word)], Script.SPACED)
    change = data.draw(st.integers(COUNTING, len(word) - COUNTING))
    whole_to_who_speaks_most(data.draw(shared(said, [change])))


@given(data=st.data(), word=one_word(60, 90))
def test_an_utterance_of_one_word_that_speakers_share_by_turns_is_whole_the_ones_who_speaks_most(
    data: st.DataObject, word: str
) -> None:
    said = written([Word(text=word)], Script.SPACED)
    changes = sorted(data.draw(st.sets(st.integers(1, 8), min_size=2, max_size=3)))
    whole_to_who_speaks_most(data.draw(shared(said, [6 * change for change in changes])))


@given(
    data=st.data(), words=st.lists(one_word(1, 3), min_size=1, max_size=2), long=one_word(60, 90)
)
def test_an_utterance_is_not_cut_at_a_space_that_is_far_from_the_change(
    data: st.DataObject, words: list[str], long: str
) -> None:
    said = written([Word(text=word) for word in [*words, long]], Script.SPACED)
    change = data.draw(st.integers(3 * len(said.text) // 5, len(said.text) - COUNTING))
    whole_to_who_speaks_most(data.draw(shared(said, [change])))


# A4: words and numbers stay whole.


@st.composite
def changing_in(draw: st.DrawFn, said: Written, spans: list[tuple[int, int]]) -> Shared:
    # An utterance in which the speakers change inside one of the spans of its text given, where
    # each of them has more than 0.35 seconds of it.
    inside = [
        at
        for start, end in spans
        for at in range(max(start + 1, COUNTING), min(end, len(said.text) - COUNTING + 1))
    ]
    assume(inside)
    return draw(shared(said, [draw(st.sampled_from(inside))]))


def broken(said: Written, begins: list[int]) -> list[str]:
    # The words and numbers of a text that a piece begins inside of.
    return [said.text[start:end] for start, end in said.words for at in begins if start < at < end]


@given(spoken=texts().flatmap(lambda said: changing_in(said, said.words)))
def test_an_utterance_is_never_cut_inside_a_number_or_a_word(spoken: Shared) -> None:
    cut = broken(spoken.said, cut_of(spoken).begins)
    assert not cut, f"A4: {spoken.said.text!r} is cut inside {cut}"


@given(spoken=transcripts(), turns=speaker_turns())
def test_no_utterance_of_a_transcript_is_cut_inside_a_number_or_a_word(
    spoken: tuple[Transcript, list[Written]], turns: list[SpeakerTurn]
) -> None:
    transcript, texts_said = spoken
    for said, cut in zip(texts_said, cuts(transcript, turns), strict=True):
        inside = broken(said, cut.begins)
        assert not inside, f"A4: {said.text!r} is cut inside {inside}"


@st.composite
def around_a_word(draw: st.DrawFn, word: str, script: Script) -> Shared:
    # An utterance of eight to twenty short words without marks, and among them the word given, in
    # which the speakers change.
    said = draw(st.lists(short_words(script), min_size=8, max_size=20))
    place = draw(st.integers(1, len(said)))
    text = written([Word(text=each) for each in [*said[:place], word, *said[place:]]], script)
    return draw(changing_in(text, [text.words[place]]))


@pytest.mark.parametrize("script", list(Script), ids=lambda script: script.name)
@pytest.mark.parametrize(
    "word", ["3.7", "10:30", "1,000,000", "example.com", "Reichenbach", "20251201", "GPT"]
)
@given(data=st.data())
def test_a_number_or_a_word_in_which_the_speakers_change_is_not_cut(
    data: st.DataObject, word: str, script: Script
) -> None:
    spoken = data.draw(around_a_word(word, script))
    cut = broken(spoken.said, cut_of(spoken).begins)
    assert not cut, f"A4: {spoken.said.text!r} is cut inside {cut}"


# A Chinese or a Japanese text writes a number or a name in Latin letters in full width at times.
@given(
    data=st.data(),
    word=st.from_regex("[\uff10-\uff19]{2,5}|[\uff21-\uff3a\uff41-\uff5a]{2,5}", fullmatch=True),
)
def test_a_run_of_letters_or_digits_of_full_width_is_not_cut(
    data: st.DataObject, word: str
) -> None:
    spoken = data.draw(around_a_word(word, Script.UNSPACED))
    cut = broken(spoken.said, cut_of(spoken).begins)
    assert not cut, f"A4: {spoken.said.text!r} is cut inside {cut}"


# Marks that stand between the characters of Chinese: those that open what follows, each with the
# one that closes it, and others that end neither a sentence nor a clause.
QUOTATIONS = (
    ("\uff08", "\uff09"),
    ("\u300c", "\u300d"),
    ("\u300e", "\u300f"),
    ("\u300a", "\u300b"),
    ("\u3010", "\u3011"),
    ("\u201c", "\u201d"),
)
OTHER_MARKS = ("\u00b7", "\u2026", "\u2014", "\u301c", "\u3003")


@st.composite
def changing_among_chinese_marks(draw: st.DrawFn) -> Shared:
    # An utterance of sixteen to twenty-four runs of one to four Chinese characters, of which some
    # stand in brackets or in quotation marks, or before other marks, but in which no sentence and
    # no clause ends; the speakers change anywhere in it.
    words: list[Word] = []
    runs = st.text(st.sampled_from(HAN), min_size=1, max_size=4)
    for text in draw(st.lists(runs, min_size=16, max_size=24)):
        opening, closing = draw(st.sampled_from([("", ""), ("", ""), *QUOTATIONS]))
        mark = draw(st.sampled_from(["", "", *OTHER_MARKS]))
        words.append(Word(text=f"{opening}{text}{closing}{mark}"))
    said = written(words, Script.UNSPACED)
    return draw(shared(said, [draw(st.integers(COUNTING, len(said.text) - COUNTING))]))


OPENING_CATEGORIES = ("Ps", "Pi")


@given(spoken=changing_among_chinese_marks())
def test_no_later_piece_begins_with_a_closing_mark_or_other_punctuation(spoken: Shared) -> None:
    begins = [piece.text[0] for piece in cut_of(spoken).pieces[1:]]
    wrong = [
        mark
        for mark in begins
        if category(mark).startswith("P") and category(mark) not in OPENING_CATEGORIES
    ]
    assert not wrong, f"A4: {spoken.said.text!r} is cut before {wrong}"


@given(spoken=changing_among_chinese_marks())
def test_no_earlier_piece_ends_with_an_opening_mark(spoken: Shared) -> None:
    ends = [piece.text[-1] for piece in cut_of(spoken).pieces[:-1]]
    wrong = [mark for mark in ends if category(mark) in OPENING_CATEGORIES]
    assert not wrong, f"A4: {spoken.said.text!r} is cut after {wrong}"


@st.composite
def changing_among_marks(draw: st.DrawFn) -> Shared:
    # An utterance of one to four short words among up to sixteen marks that stand alone, in which
    # the speakers change anywhere.
    words = draw(st.lists(short_words(Script.SPACED), min_size=1, max_size=4))
    marks = draw(st.lists(marks_alone, min_size=8, max_size=16))
    said = draw(st.permutations([Word(text=text) for text in [*words, *marks]]))
    text = written(said, Script.SPACED)
    return draw(shared(text, [draw(st.integers(COUNTING, len(text.text) - COUNTING))]))


@given(
    spoken=st.one_of(
        changing_among_marks(), texts().flatmap(lambda said: changing_in(said, said.words))
    )
)
def test_each_piece_of_an_utterance_holds_a_letter_or_a_digit(spoken: Shared) -> None:
    pieces = [piece.text for piece in cut_of(spoken).pieces]
    wordless = [text for text in pieces if not any(map(str.isalnum, text))]
    assert not wordless, (
        f"A4: {spoken.said.text!r} is cut into pieces of which {wordless} hold no letter and no "
        "digit"
    )
