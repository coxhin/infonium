from collections.abc import Mapping

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from infonium.document import SpeakerId
from tests.talks import (
    AT_LENGTH,
    CALLED_AT_THE_END,
    CALLED_AT_THE_START,
    INTRODUCTIONS,
    OF_SOMEONE,
    UNANNOUNCED,
    Line,
    Talk,
    announced_with,
    called_at_the_end,
    changes,
    introducing,
    names_found,
    talks,
)
from tests.voices import Script

# The judgments of N4: the names of speakers who are called by them, or who say them of others.


@st.composite
def introducing_some(draw: st.DrawFn, talk: Talk, but: SpeakerId) -> Talk:
    # The talk, in which some of its speakers but the one given say their own names.
    others = [speaker for speaker in talk.names if speaker != but]
    return draw(introducing(talk, draw(st.lists(st.sampled_from(others), unique=True))))


@given(data=st.data(), talk=talks().filter(changes))
def test_who_speaks_next_after_being_called_at_the_end_of_a_turn_is_recognised(
    data: st.DataObject, talk: Talk
) -> None:
    place = data.draw(st.sampled_from(changes(talk)))
    called = str(talk.lines[place + 1].speaker)
    told = data.draw(introducing_some(talk, called))
    told = data.draw(called_at_the_end(told, talk.names[called], place))
    found = names_found(told, talk.names)
    assert found.get(called) == talk.names[called], (
        f"N4: {called} speaks next after {told.lines[place].said[-1]!r} and is not recognised by "
        f"that name: {found}"
    )


@given(data=st.data(), talk=talks().filter(changes))
def test_who_speaks_next_after_being_called_far_from_the_end_of_a_turn_is_not_recognised(
    data: st.DataObject, talk: Talk
) -> None:
    place = data.draw(st.sampled_from(changes(talk)))
    called = str(talk.lines[place + 1].speaker)
    told = data.draw(called_at_the_end(talk, talk.names[called], place))
    far = AT_LENGTH[talk.script] * 8
    told.lines[place].said = [*far, *told.lines[place].said, *far]
    found = names_found(told, {called: talk.names[called]})
    assert found == {}, (
        f"N4: {called} speaks next after a turn that calls {talk.names[called]} long before it "
        f"ends, and is recognised by it: {found}"
    )


@given(data=st.data(), talk=talks().filter(changes))
def test_who_spoke_just_before_being_called_at_the_start_of_a_turn_is_recognised(
    data: st.DataObject, talk: Talk
) -> None:
    place = data.draw(st.sampled_from(changes(talk)))
    called = str(talk.lines[place].speaker)
    told = data.draw(introducing_some(talk, called))
    form = data.draw(st.sampled_from(CALLED_AT_THE_START[talk.script]))
    told.lines[place].said += AT_LENGTH[talk.script]
    told.lines[place + 1].said[:0] = [form.format(name=talk.names[called]), *AT_LENGTH[talk.script]]
    found = names_found(told, talk.names)
    assert found.get(called) == talk.names[called], (
        f"N4: {called} speaks just before {told.lines[place + 1].said[0]!r} and is not recognised "
        f"by that name: {found}"
    )


# A question that is put to someone by name.
QUESTIONS = {script: forms[:1] for script, forms in CALLED_AT_THE_END.items()}


@st.composite
def short_turns(draw: st.DrawFn, forms: Mapping[Script, tuple[str, ...]], called: int) -> Talk:
    # A talk of three turns, the second of them one sentence in which who speaks in the turn of
    # the number given is called by name, of three speakers, or of two who take turns.
    talk = draw(talks())
    first, calling, *others = draw(st.permutations(list(talk.names)))
    turns = [first, calling, draw(st.sampled_from([first, *others]))]
    form = draw(st.sampled_from(forms[talk.script]))
    said = [AT_LENGTH[talk.script], [form.format(name=talk.names[turns[called]])]]
    lines = [Line(speaker=turn, said=said[turn == calling]) for turn in turns]
    return talk.model_copy(update={"lines": lines})


@given(talk=short_turns(QUESTIONS, called=2))
def test_who_speaks_next_after_a_turn_that_is_a_question_to_them_is_recognised(talk: Talk) -> None:
    called = str(talk.lines[2].speaker)
    found = names_found(talk, {called: talk.names[called]})
    assert found == {called: talk.names[called]}, (
        f"N4: {called} speaks next after {talk.lines[1].said[0]!r}, which is all of a turn, and is "
        f"not recognised by that name: {found}"
    )


@given(talk=short_turns(CALLED_AT_THE_START, called=0))
def test_who_spoke_just_before_a_turn_that_is_an_answer_to_them_is_recognised(talk: Talk) -> None:
    called = str(talk.lines[0].speaker)
    found = names_found(talk, {called: talk.names[called]})
    assert found == {called: talk.names[called]}, (
        f"N4: {called} speaks just before {talk.lines[1].said[0]!r}, which is all of a turn, and "
        f"is not recognised by that name: {found}"
    )


@pytest.mark.parametrize(
    ("forms", "called", "other"),
    [(QUESTIONS, 2, 0), (CALLED_AT_THE_START, 0, 2)],
    ids=["a question", "an answer"],
)
@given(data=st.data())
def test_a_call_in_a_short_turn_is_not_for_its_other_neighbour(
    data: st.DataObject, forms: Mapping[Script, tuple[str, ...]], called: int, other: int
) -> None:
    talk = data.draw(short_turns(forms, called))
    turns = [str(line.speaker) for line in talk.lines]
    assume(turns[called] != turns[other])
    found = names_found(talk, {turns[other]: talk.names[turns[called]]})
    assert found == {}, (
        f"N4: {talk.lines[1].said[0]!r}, which is all of a turn, calls {turns[called]}, and the "
        f"speaker on its other side, to whom the reply gives the name, is recognised by it: {found}"
    )


# What a neighbour of a turn says there, in letters, of which a Chinese character counts three: too
# few for anything to be told by it, or enough.
FEW = {
    Script.SPACED: st.one_of(st.just(39), st.integers(1, 39)),
    Script.UNSPACED: st.one_of(st.just(13), st.integers(1, 13)),
}
ENOUGH = {Script.SPACED: st.integers(40, 80), Script.UNSPACED: st.integers(14, 27)}
LETTER = {Script.SPACED: "e", Script.UNSPACED: "天"}
SPOKEN_OF = {
    Script.SPACED: ("With us today is {name}.", "We read the letters of {name}."),
    Script.UNSPACED: ("今天的嘉宾是{name}。", "我们读过{name}的信。"),
}


@st.composite
def called_beside(
    draw: st.DrawFn, talk: Talk, letters: Mapping[Script, st.SearchStrategy[int]]
) -> Talk:
    # The first three speakers of a talk, or the two it has. One of them calls the second by name,
    # at the end of a long turn before theirs or at the start of one after it, in which the second
    # says nothing but so many letters. The others' turns are long.
    caller, called, *others = list(talk.names)[:3]
    script = talk.script
    short = Line(speaker=called, said=[LETTER[script] * draw(letters[script])])
    long = [Line(speaker=other, said=[*AT_LENGTH[script]]) for other in [*others, caller]]
    if draw(st.booleans()):
        form = draw(st.sampled_from(CALLED_AT_THE_END[script]))
        calling = Line(
            speaker=caller, said=[*AT_LENGTH[script], form.format(name=talk.names[called])]
        )
        lines = [*long[:-1], calling, short, *long]
    else:
        form = draw(st.sampled_from(CALLED_AT_THE_START[script]))
        calling = Line(
            speaker=caller, said=[form.format(name=talk.names[called]), *AT_LENGTH[script]]
        )
        lines = [*long, short, calling, *long[:-1]]
    return talk.model_copy(update={"lines": lines})


@given(data=st.data(), talk=talks())
def test_who_says_fewer_than_40_letters_beside_a_turn_is_not_recognised_by_a_call_in_it(
    data: st.DataObject, talk: Talk
) -> None:
    told = data.draw(called_beside(talk, FEW))
    called = list(talk.names)[1]
    given_to = data.draw(st.one_of(st.just(called), st.sampled_from(list(talk.names))))
    found = names_found(told, {given_to: talk.names[called]})
    assert found == {}, (
        f"N4: {called} says fewer than 40 letters beside a turn that calls {talk.names[called]}, "
        f"and the name, which the reply gives to {given_to}, is recognised: {found}"
    )


@given(data=st.data(), talk=talks())
def test_who_says_40_letters_or_more_beside_a_turn_is_recognised_by_a_call_in_it(
    data: st.DataObject, talk: Talk
) -> None:
    told = data.draw(called_beside(talk, ENOUGH))
    called = list(talk.names)[1]
    found = names_found(told, {called: talk.names[called]})
    assert found == {called: talk.names[called]}, (
        f"N4: {called} says 40 letters or more beside a turn that calls {talk.names[called]}, and "
        f"is not recognised by the name: {found}"
    )


@given(data=st.data(), talk=talks(), times=st.integers(1, 4), announced=st.booleans())
def test_who_speaks_next_after_a_name_is_merely_said_is_not_recognised_by_it(
    data: st.DataObject, talk: Talk, times: int, announced: bool
) -> None:
    sayer, spoken_of = list(talk.names)[:2]
    name, script = talk.names[spoken_of], talk.script
    lines: list[Line] = []
    for _ in range(times):
        form = data.draw(st.sampled_from([*SPOKEN_OF[script], *OF_SOMEONE[script]]))
        words = data.draw(st.sampled_from([[LETTER[script] * 9], AT_LENGTH[script]]))
        lines += [
            Line(speaker=sayer, said=[*AT_LENGTH[script], form.format(name=name)]),
            Line(speaker=spoken_of, said=[*words]),
        ]
    told = talk.model_copy(update={"lines": lines})
    announcement = data.draw(announced_with([name])) if announced else UNANNOUNCED
    found = names_found(told, {spoken_of: name}, announcement)
    assert found == {}, (
        f"N4: {spoken_of} speaks next {times} times after a turn that ends by speaking of {name}, "
        f"and is recognised by that name: {found}"
    )


@given(data=st.data(), talk=talks())
def test_who_gives_their_own_name_in_a_turn_of_few_letters_is_recognised_by_it(
    data: st.DataObject, talk: Talk
) -> None:
    speaker, *others = list(talk.names)
    own_name = data.draw(st.sampled_from(INTRODUCTIONS[talk.script]))
    lines = [Line(speaker=other, said=[*AT_LENGTH[talk.script]]) for other in others]
    place = data.draw(st.integers(0, len(lines)))
    lines.insert(place, Line(speaker=speaker, said=[own_name.format(name=talk.names[speaker])]))
    told = talk.model_copy(update={"lines": lines})
    found = names_found(told, {speaker: talk.names[speaker]})
    assert found == {speaker: talk.names[speaker]}, (
        f"N4: {speaker} says nothing but {lines[place].said} and is not recognised by the name: "
        f"{found}"
    )


# Parts of a name that are what nobody is called by: titles, and words without a capital.
NOBODYS_OWN = [
    ("Dr Ann Lee", "Dr"),
    ("Judge Ann Lee", "Judge"),
    ("Vincent van Gogh", "van"),
    ("Maria dos Santos", "dos"),
]


@pytest.mark.parametrize(("name", "word"), NOBODYS_OWN)
@given(data=st.data(), talk=talks().filter(changes))
def test_who_is_called_by_a_title_or_a_word_without_a_capital_is_not_recognised_by_it(
    data: st.DataObject, talk: Talk, name: str, word: str
) -> None:
    place = data.draw(st.sampled_from(changes(talk)))
    called = str(talk.lines[place + 1].speaker)
    told = data.draw(called_at_the_end(talk, word, place))
    found = names_found(told, {called: name}, data.draw(announced_with([name])))
    assert found == {}, (
        f"N4: {called} speaks next after {told.lines[place].said[-1]!r}, and is recognised as "
        f"{name}: {found}"
    )


@given(data=st.data(), talk=talks().filter(changes))
def test_a_word_that_two_of_the_named_people_share_calls_neither(
    data: st.DataObject, talk: Talk
) -> None:
    place = data.draw(st.sampled_from(changes(talk)))
    called = str(talk.lines[place + 1].speaker)
    other = data.draw(st.sampled_from([each for each in talk.names if each != called]))
    shared, *firsts = data.draw(st.permutations(["Lee", "Quist", "Ford"]))
    names = {called: f"{firsts[0]} {shared}", other: f"{firsts[1]} {shared}"}
    told = data.draw(called_at_the_end(talk, shared, place))
    found = names_found(told, names, data.draw(announced_with(names.values())))
    assert found == {}, (
        f"N4: {called} speaks next after {told.lines[place].said[-1]!r}, which is a word of both "
        f"names, {names}, and of these are recognised {found}"
    )


@given(data=st.data(), talk=talks().filter(lambda talk: len(talk.names) > 2))
def test_a_turn_that_ends_with_two_names_calls_neither(data: st.DataObject, talk: Talk) -> None:
    caller, called, other = data.draw(st.permutations(list(talk.names)))[:3]
    forms = st.sampled_from(CALLED_AT_THE_END[talk.script])
    calls = [
        data.draw(forms).format(name=talk.names[each])
        for each in data.draw(st.permutations([called, other]))
    ]
    said = AT_LENGTH[talk.script]
    lines = [
        Line(speaker=caller, said=[*said, *calls]),
        Line(speaker=called, said=[*said]),
        Line(speaker=other, said=[*said]),
    ]
    names = {each: talk.names[each] for each in data.draw(st.permutations([called, other]))}
    found = names_found(talk.model_copy(update={"lines": lines}), names)
    assert found == {}, (
        f"N4: {called} speaks next after a turn that ends {calls}, with two names, and of these "
        f"are recognised {found}"
    )


@given(data=st.data(), talk=talks())
def test_who_only_says_a_name_of_someone_else_is_not_recognised_by_it(
    data: st.DataObject, talk: Talk
) -> None:
    speaker, name = data.draw(st.sampled_from(list(talk.names.items())))
    told = data.draw(introducing_some(talk, speaker))
    theirs = [line for line in told.lines if line.speaker == speaker]
    forms = st.lists(st.sampled_from(OF_SOMEONE[talk.script]), min_size=1, max_size=3)
    for form in data.draw(forms):
        line = data.draw(st.sampled_from(theirs))
        line.said.insert(data.draw(st.integers(0, len(line.said))), form.format(name=name))
    found = names_found(told, talk.names)
    assert speaker not in found, (
        f"N4: {speaker}, who only says {name} of someone else, is recognised by that name: {found}"
    )


def weighed(talk: Talk, calls: list[str], remark: str, remarks: int) -> Talk:
    # A talk of two speakers who take turns at length: the second ends so many turns with the calls
    # given, and the first speaks of someone by name in the middle of so many.
    one, other = list(talk.names)[:2]
    said = AT_LENGTH[talk.script]
    lines = [
        Line(speaker=speaker, said=words)
        for turn in range(max(len(calls), remarks) + 1)
        for speaker, words in (
            (other, [*said, *calls[turn : turn + 1]]),
            (one, [*said, *([remark] if turn < remarks else []), *said]),
        )
    ]
    return talk.model_copy(update={"lines": lines})


@given(data=st.data(), talk=talks(), called=st.integers(0, 3), says=st.integers(0, 4))
def test_who_is_called_by_a_name_is_recognised_where_they_say_it_of_someone_less_often(
    data: st.DataObject, talk: Talk, called: int, says: int
) -> None:
    speaker, name = next(iter(talk.names.items()))
    forms = st.sampled_from(CALLED_AT_THE_END[talk.script])
    calls = [data.draw(forms).format(name=name) for _ in range(called)]
    remark = data.draw(st.sampled_from(OF_SOMEONE[talk.script])).format(name=name)
    found = names_found(weighed(talk, calls, remark, says), {speaker: name})
    assert found == ({speaker: name} if called > says else {}), (
        f"N4: {speaker} is called {name} {called} times, and says {name} of someone {says} times, "
        f"and of the name is recognised: {found}"
    )


@given(data=st.data(), talk=talks(), gives=st.integers(1, 2), says=st.integers(0, 8))
def test_who_gives_their_own_name_is_recognised_where_they_say_it_less_than_thrice_as_often(
    data: st.DataObject, talk: Talk, gives: int, says: int
) -> None:
    speaker, name = next(iter(talk.names.items()))
    remark = data.draw(st.sampled_from(OF_SOMEONE[talk.script])).format(name=name)
    told = weighed(talk, [], remark, says)
    own_turns = [line for line in told.lines if line.speaker == speaker]
    for _ in range(gives):
        own_name = data.draw(st.sampled_from(INTRODUCTIONS[talk.script])).format(name=name)
        data.draw(st.sampled_from(own_turns)).said.insert(0, own_name)
    found = names_found(told, {speaker: name})
    assert found == ({speaker: name} if 3 * gives > says else {}), (
        f"N2: {speaker} gives {name} as their own {gives} times, and says {name} of someone {says} "
        f"times, and of the name is recognised: {found}"
    )
