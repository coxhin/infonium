from collections.abc import Callable
from difflib import SequenceMatcher

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from pydantic import BaseModel

from infonium.announcement import Announcement
from infonium.document import SpeakerId
from infonium.speakers.names import NamedVoice, VoiceNames, recognised
from tests.talks import (
    NO_NAMES,
    Talk,
    announced_with,
    called_at_the_end,
    changes,
    introducing,
    names_found,
    talks,
)

# The judgments of N11, how a recognised name is spelled: as it is said, or as it is written where
# the recording is announced, which the model gives beside it.

# The letters of names, and those of the names of others, which hold none of the same.
LETTERS = "abdegiklmnoprtu"
OTHERS = "cfhjqsvwxyz"
# The ratio of difflib from which on two names are spelled much alike.
MUCH_ALIKE = 0.7


class Spelled(BaseModel):
    # A name as a model gives it, as it is said and as it is written, and which of the two its
    # bearer is to go by where the recording is announced with the second.
    who: str | None
    written: str
    goes_by: str


class Spoken(BaseModel):
    # A talk, and how the names of its speakers are spelled.
    talk: Talk
    spelled: dict[SpeakerId, Spelled]


@st.composite
def made_up(draw: st.DrawFn, initial: str, letters: str) -> str:
    # A word of seven letters, the first of them as given and no other twice.
    return initial + "".join(draw(st.permutations(letters))[:6])


@st.composite
def heard_otherwise(draw: st.DrawFn, word: str) -> str:
    # A word with another letter in one place, as a recogniser may hear it.
    place = draw(st.integers(1, 6))
    letter = draw(st.sampled_from([letter for letter in LETTERS if letter not in word]))
    return f"{word[:place]}{letter}{word[place + 1 :]}"


def spelled_alike(one: str, other: str) -> bool:
    # Whether two names are spelled much alike, whichever of them is compared with the other.
    one, other = one.casefold(), other.casefold()
    ratios = (SequenceMatcher(None, one, other).ratio(), SequenceMatcher(None, other, one).ratio())
    return min(ratios) >= MUCH_ALIKE


@st.composite
def the_same_name(draw: st.DrawFn, first: str, last: str) -> Spelled:
    # A name of two words that is written as it is said; or said with other letters in one word, or
    # in both where the names are spelled much alike, in another case, by one of its words alone, or
    # with another word for one of them, which is unlike it, the other in any case.
    written = f"{first} {last}"
    heard_first, heard_last = draw(heard_otherwise(first)), draw(heard_otherwise(last))
    said = [
        written,
        f"{heard_first} {last}",
        f"{first} {heard_last}",
        f"{first.upper()} {heard_last}",
        written.lower(),
        first,
        last,
    ]
    unlike = draw(made_up("Y", OTHERS))
    said += [f"{first} {unlike}", f"{first.upper()} {unlike}", f"{unlike} {last.upper()}"]
    if spelled_alike(f"{heard_first} {heard_last}", written):
        said.insert(1, f"{heard_first} {heard_last}")
    return Spelled(who=draw(st.sampled_from(said)), written=written, goes_by=written)


@st.composite
def another_name(draw: st.DrawFn, first: str, last: str) -> Spelled:
    # A name of two words, beside which one word of it is written, or the name of somebody else, of
    # one word or two, that holds none of its letters.
    strangers = [draw(made_up(initial, OTHERS)) for initial in "CF"]
    written = draw(st.sampled_from([first, last, strangers[0], " ".join(strangers)]))
    return Spelled(who=f"{first} {last}", written=written, goes_by=f"{first} {last}")


SpelledName = Callable[[str, str], st.SearchStrategy[Spelled]]


def as_said(name: Spelled) -> str:
    return name.who or ""


def as_written(name: Spelled) -> str:
    return name.written


@st.composite
def spoken(
    draw: st.DrawFn, *kinds: SpelledName, spelling: Callable[[Spelled], str] = as_said
) -> Spoken:
    # A talk whose speakers have names of the kinds given, and say them in the spelling given.
    talk = draw(talks())
    initials = iter(draw(st.permutations("ABDEGIKLMNOPRTU")))
    spelled = {
        speaker: draw(
            draw(st.sampled_from(kinds))(
                *(draw(made_up(next(initials), LETTERS)) for _ in range(2))
            )
        )
        for speaker in talk.names
    }
    own_names = {speaker: spelling(name) for speaker, name in spelled.items()}
    told = talk.model_copy(update={"names": own_names})
    return Spoken(talk=draw(introducing(told, list(own_names))), spelled=spelled)


def found_of(
    talk: Talk, spelled: dict[SpeakerId, Spelled], announced: Announcement
) -> dict[SpeakerId, str]:
    # Who the speakers of a talk are found to be, where the model spells their names as given.
    voices = [
        NamedVoice(speaker=speaker, told_by="said", who=name.who, written=name.written)
        for speaker, name in spelled.items()
    ]
    return recognised(talk.utterances(), announced, VoiceNames(voices=voices))


def names(spelled: dict[SpeakerId, Spelled]) -> dict[SpeakerId, str]:
    return {speaker: name.goes_by for speaker, name in spelled.items()}


def all_written(told: Spoken) -> list[str]:
    return [name.written for name in told.spelled.values()]


EXAMPLES = [
    ("Myles Parks", "Miles Parks", "Miles Parks"),
    ("Gene Demby", "Gene", "Gene Demby"),
    ("Widlor Meranku", "Widlore Mérancourt", "Widlore Mérancourt"),
    ("Roland", "Roland Shoemaker", "Roland Shoemaker"),
    ("小亚", "约小亚", "约小亚"),
    ("约小亚", "小亚", "约小亚"),
    (None, "Dwarkesh Patel", "Dwarkesh Patel"),
    ("Carrie", "Miles Parks", "Carrie"),
    ("Dr Zabodek", "Dr Filwyn", "Dr Zabodek"),
    ("Al Bremok", "Al Fynchis", "Al Bremok"),
]


@pytest.mark.parametrize(("who", "written", "goes_by"), EXAMPLES)
@given(data=st.data(), talk=talks())
def test_a_speaker_goes_by_the_spelling_that_the_rule_tells(
    data: st.DataObject, talk: Talk, who: str | None, written: str, goes_by: str
) -> None:
    speaker = data.draw(st.sampled_from(list(talk.names)))
    told = talk.model_copy(update={"names": {speaker: who or written}})
    told = data.draw(introducing(told, [speaker]))
    announced = data.draw(announced_with([written]))
    spelled = Spelled(who=who, written=written, goes_by=goes_by)
    found = found_of(told, {speaker: spelled}, announced)
    assert found == {speaker: goes_by}, (
        f"N11: who says that they are {who or written}, where the model gives {who} as it is said "
        f"and {written} as it is written, goes by {found}, not by {goes_by}"
    )


@given(data=st.data(), told=spoken(the_same_name))
def test_a_speaker_goes_by_the_name_as_it_is_written_where_it_is_the_same_name(
    data: st.DataObject, told: Spoken
) -> None:
    announced = data.draw(announced_with(all_written(told)))
    found = found_of(told.talk, told.spelled, announced)
    assert found == names(told.spelled), (
        f"N11: speakers who say that they are {told.talk.names}, in a recording announced with "
        f"{all_written(told)}, go by {found}"
    )


@given(data=st.data(), told=spoken(another_name))
def test_a_speaker_goes_by_the_name_as_it_is_said_where_another_is_written(
    data: st.DataObject, told: Spoken
) -> None:
    announced = data.draw(announced_with(all_written(told)))
    found = found_of(told.talk, told.spelled, announced)
    assert found == names(told.spelled), (
        f"N11: speakers who say that they are {told.talk.names}, beside which the model gives "
        f"others' names or parts of theirs as written, {all_written(told)}, go by {found}"
    )


NOT_AS_WRITTEN = (
    lambda name: f"{name}s",
    lambda name: f"Mc{name}",
    lambda name: name.upper(),
    lambda name: name.lower(),
    lambda name: "-".join(name.split()),
    lambda name: "nobody",
)


@given(data=st.data(), told=spoken(the_same_name, another_name))
def test_a_spelling_that_stands_nowhere_in_the_announcement_changes_nothing(
    data: st.DataObject, told: Spoken
) -> None:
    others = [data.draw(st.sampled_from(NOT_AS_WRITTEN))(name) for name in all_written(told)]
    assume(not set(others) & set(all_written(told)))
    announced = data.draw(announced_with(others))
    unwritten = [
        NamedVoice(speaker=speaker, who=name.who) for speaker, name in told.spelled.items()
    ]
    expected = recognised(told.talk.utterances(), announced, VoiceNames(voices=unwritten))
    found = found_of(told.talk, told.spelled, announced)
    assert found == expected == told.talk.names, (
        f"N11: speakers who say that they are {told.talk.names}, beside which the model gives "
        f"{all_written(told)} as written, which {announced} does not hold, go by {found}, and "
        f"without it by {expected}"
    )


@given(data=st.data(), told=spoken(the_same_name), nothing=st.sampled_from(NO_NAMES))
def test_a_spelling_that_shows_nothing_changes_nothing(
    data: st.DataObject, told: Spoken, nothing: str
) -> None:
    blank = {
        speaker: name.model_copy(update={"written": nothing})
        for speaker, name in told.spelled.items()
    }
    found = found_of(told.talk, blank, data.draw(announced_with(["nobody", nothing])))
    assert found == told.talk.names, (
        f"N11: speakers who say that they are {told.talk.names}, beside which the model gives "
        f"{nothing!r} as written, which is no name, go by {found}"
    )


@given(data=st.data(), told=spoken(the_same_name, spelling=as_written))
def test_a_speaker_who_says_the_name_as_it_is_written_goes_by_it(
    data: st.DataObject, told: Spoken
) -> None:
    announced = data.draw(announced_with(all_written(told)))
    found = found_of(told.talk, told.spelled, announced)
    assert found == names(told.spelled), (
        f"N11: speakers who say that they are {told.talk.names}, which the model gives as "
        f"{told.spelled}, go by {found}"
    )


# What people are called by in short: a word of their name, or of a Chinese one of three characters
# the last two.
IN_SHORT = [
    ("Boris Vian", "Boris"),
    ("Boris Vian", "Vian"),
    ("Judge Ann Lee", "Ann"),
    ("Vincent van Gogh", "Gogh"),
    ("王小波", "小波"),
    ("约小亚", "小亚"),
]


@pytest.mark.parametrize(("name", "short"), IN_SHORT)
@given(data=st.data(), talk=talks().filter(changes))
def test_a_speaker_who_is_called_in_short_is_recognised(
    data: st.DataObject, talk: Talk, name: str, short: str
) -> None:
    place = data.draw(st.sampled_from(changes(talk)))
    called = str(talk.lines[place + 1].speaker)
    told = data.draw(called_at_the_end(talk, short, place))
    found = names_found(told, {called: name}, data.draw(announced_with([name])))
    assert found == {called: name}, (
        f"N11: {called} speaks next after {told.lines[place].said[-1]!r}, which calls {name} in "
        f"short, and is recognised as {found}"
    )


@given(data=st.data(), talk=talks().filter(changes))
def test_a_speaker_who_is_called_by_a_word_of_either_spelling_goes_by_the_one_that_is_written(
    data: st.DataObject, talk: Talk
) -> None:
    place = data.draw(st.sampled_from(changes(talk)))
    called = str(talk.lines[place + 1].speaker)
    first, last = (data.draw(made_up(initial, LETTERS)) for initial in "BD")
    name = data.draw(the_same_name(first, last))
    said = [*(name.who or "").split(), *name.written.split()]
    word = data.draw(st.sampled_from([word for word in said if word[0].isupper()]))
    told = data.draw(called_at_the_end(talk, word, place))
    told.lines[place].said.insert(1, f"We read of {as_said(name)} again.")
    found = found_of(told, {called: name}, data.draw(announced_with([name.written])))
    assert found == {called: name.written}, (
        f"N11: {called} speaks next after {told.lines[place].said[-1]!r}, which calls {name} by a "
        f"word of either spelling, and goes by {found}"
    )


@given(
    data=st.data(),
    told=spoken(the_same_name, spelling=as_written),
    nothing=st.sampled_from([None, *NO_NAMES]),
)
def test_where_no_name_is_said_the_one_that_is_written_is_taken(
    data: st.DataObject, told: Spoken, nothing: str | None
) -> None:
    unsaid = {
        speaker: name.model_copy(update={"who": nothing}) for speaker, name in told.spelled.items()
    }
    found = found_of(told.talk, unsaid, data.draw(announced_with(all_written(told))))
    assert found == names(told.spelled), (
        f"N11: speakers who say that they are {told.talk.names}, of whom the model gives no name "
        f"as said ({nothing!r}) but the one written in the announcement, go by {found}"
    )


@given(
    data=st.data(),
    told=spoken(the_same_name, spelling=as_written),
    nothing=st.sampled_from([None, *NO_NAMES]),
)
def test_where_no_name_is_said_and_none_stands_in_the_announcement_nobody_is_named(
    data: st.DataObject, told: Spoken, nothing: str | None
) -> None:
    unsaid = {
        speaker: name.model_copy(update={"who": nothing}) for speaker, name in told.spelled.items()
    }
    found = found_of(told.talk, unsaid, data.draw(announced_with(["nobody"])))
    assert found == {}, (
        f"N11: speakers of whom the model gives no name as said ({nothing!r}), and {told.spelled} "
        f"as written, which the announcement does not hold, go by {found}"
    )


@given(data=st.data(), talk=talks())
def test_where_a_word_of_the_name_said_is_nowhere_the_one_that_is_written_is_taken(
    data: st.DataObject, talk: Talk
) -> None:
    speaker = data.draw(st.sampled_from(list(talk.names)))
    first, last = (data.draw(made_up(initial, LETTERS)) for initial in "BD")
    told = talk.model_copy(update={"names": {speaker: first}})
    told = data.draw(introducing(told, [speaker]))
    name = Spelled(
        who=f"{first} {data.draw(made_up('Y', OTHERS))}",
        written=f"{first} {last}",
        goes_by=f"{first} {last}",
    )
    found = found_of(told, {speaker: name}, data.draw(announced_with([name.written])))
    assert found == {speaker: name.written}, (
        f"N11: {speaker} says that they are {first}, the model gives {name}, whose name as it is "
        f"said holds a word that stands nowhere, and {speaker} goes by {found}"
    )


@given(data=st.data(), told=spoken(the_same_name, another_name))
def test_the_name_shown_is_the_one_said_or_one_that_stands_in_the_announcement(
    data: st.DataObject, told: Spoken
) -> None:
    standing = data.draw(st.sets(st.sampled_from(all_written(told))))
    found = found_of(told.talk, told.spelled, data.draw(announced_with(sorted(standing))))
    shown = {
        speaker: name
        for speaker, name in found.items()
        if name != told.spelled[speaker].who
        and not (name == told.spelled[speaker].written and name in standing)
    }
    assert not shown, (
        f"N11: {shown} are shown, which are neither the names said nor, of those written, ones "
        f"that stand in the announcement, {standing}: {told.spelled}"
    )


@given(data=st.data(), told=spoken(the_same_name, another_name))
def test_the_names_of_the_wrong_speakers_are_not_recognised_however_they_are_spelled(
    data: st.DataObject, told: Spoken
) -> None:
    spelled = list(told.spelled.values())
    step = data.draw(st.integers(1, len(spelled) - 1))
    wrong = dict(zip(told.spelled, [*spelled[step:], *spelled[:step]], strict=True))
    found = found_of(told.talk, wrong, data.draw(announced_with(all_written(told))))
    assert found == {}, (
        f"N11: speakers who say that they are {told.talk.names}, and to whom the model gives "
        f"{wrong}, are recognised as {found}"
    )


@given(data=st.data(), talk=talks())
def test_a_spelling_that_the_reply_gives_to_two_speakers_is_shown_of_neither(
    data: st.DataObject, talk: Talk
) -> None:
    first, last = (data.draw(made_up(initial, LETTERS)) for initial in "BD")
    both = {
        speaker: data.draw(the_same_name(first, last))
        for speaker in data.draw(st.permutations(list(talk.names)))[:2]
    }
    assume(len(set(map(as_said, both.values()))) > 1)
    told = talk.model_copy(update={"names": {one: as_said(name) for one, name in both.items()}})
    told = data.draw(introducing(told, list(both)))
    found = found_of(told, both, data.draw(announced_with([f"{first} {last}"])))
    assert f"{first} {last}" not in found.values(), (
        f"N11: {first} {last}, which the reply gives as written to two speakers, {both}, is shown: "
        f"{found}"
    )
