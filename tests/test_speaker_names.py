from enum import StrEnum

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from infonium.document import SpeakerId
from infonium.speakers.names import NamedVoice, VoiceNames, recognised
from tests.talks import (
    AT_LENGTH,
    NAMES_IN_LETTERS,
    NO_NAMES,
    OF_SOMEONE,
    OUTSIDERS,
    SOMEONES_OWN,
    UNANNOUNCED,
    Line,
    Talk,
    announced_with,
    announcements,
    introduced,
    introducing,
    names_found,
    replies,
    reply,
    talks,
)
from tests.voices import VOICES, Script

# The judgments of N1 to N3 and N10: which of the names that a model gives the speakers of a
# recording are recognised by what is said in it.


# The names of two capitalised words or more of people who speak in no recording here.
STRANGERS = ("Carl Sagan", "Ruth Adler", "Ivan Petrov", "Mary Jo Quist")


# N1: what may be recognised at all.


def names_given(voices: VoiceNames) -> set[tuple[str, str]]:
    # Whom a reply gives which name, without the white space around it.
    return {(voice.speaker, (voice.who or "").strip()) for voice in voices.voices}


@given(data=st.data(), talk=introduced)
def test_a_speaker_is_recognised_only_by_a_name_that_the_reply_gives_them(
    data: st.DataObject, talk: Talk
) -> None:
    voices = data.draw(replies(talk))
    found = recognised(talk.utterances(), UNANNOUNCED, voices)
    ungiven = set(found.items()) - names_given(voices)
    assert not ungiven, f"N1: {ungiven} are recognised, where the reply gives {voices.voices}"


@given(data=st.data(), talk=introduced)
def test_a_name_that_the_reply_gives_to_several_speakers_is_recognised_of_none(
    data: st.DataObject, talk: Talk
) -> None:
    voices = data.draw(replies(talk))
    found = recognised(talk.utterances(), UNANNOUNCED, voices)
    given_names = [name for speaker, name in names_given(voices) if speaker in talk.names]
    several = [(whose, name) for whose, name in found.items() if given_names.count(name) > 1]
    assert not several, f"N1: {several} are recognised, which the reply gives to others too"


@given(data=st.data(), talk=introduced)
def test_a_speaker_to_whom_the_reply_gives_two_names_is_not_recognised(
    data: st.DataObject, talk: Talk
) -> None:
    twice = data.draw(st.sampled_from(list(talk.names)))
    second = NamedVoice(speaker=twice, who=data.draw(st.sampled_from(STRANGERS)))
    voices = data.draw(st.permutations([*reply(talk.names).voices, second]))
    announced = data.draw(announced_with(STRANGERS))
    found = recognised(talk.utterances(), announced, VoiceNames(voices=voices))
    assert twice not in found, (
        f"N1: {twice}, to whom the reply gives {talk.names[twice]} and {second.who}, is recognised "
        f"as {found[twice]}"
    )


@given(data=st.data(), talk=introduced, nothing=st.sampled_from(NO_NAMES))
def test_what_is_no_name_is_never_recognised(data: st.DataObject, talk: Talk, nothing: str) -> None:
    nameless = data.draw(st.sampled_from(list(talk.names)))
    told = talk.model_copy(update={"names": {**talk.names, nameless: nothing}})
    told = data.draw(introducing(told, [nameless]))
    found = names_found(told, told.names, data.draw(announcements([nothing])))
    assert nameless not in found, f"N1: {nothing!r}, which is no name, is recognised: {found}"


# N2: speakers who give their own names.


@given(data=st.data(), talk=talks())
def test_speakers_who_give_their_own_names_are_recognised_by_them(
    data: st.DataObject, talk: Talk
) -> None:
    speakers = st.lists(st.sampled_from(list(talk.names)), min_size=1, unique=True)
    own_names = {speaker: talk.names[speaker] for speaker in data.draw(speakers)}
    told = data.draw(introducing(talk, list(own_names)))
    announced = data.draw(announcements([*talk.names.values(), *OUTSIDERS]))
    found = names_found(told, talk.names, announced)
    assert {speaker: found.get(speaker) for speaker in own_names} == own_names, (
        f"N2: speakers who say that they are {own_names}, where the reply gives {talk.names}, are "
        f"recognised as {found}"
    )


@given(
    data=st.data(),
    talk=talks(languages=st.just(Script.SPACED)),
    greeting=st.sampled_from(["Hello, ", "Hi everyone, ", "Good evening and welcome, "]),
)
def test_a_speaker_who_says_after_a_greeting_that_they_are_here_is_recognised(
    data: st.DataObject, talk: Talk, greeting: str
) -> None:
    line = data.draw(st.sampled_from([line for line in talk.lines if line.speaker]))
    name = talk.names[str(line.speaker)]
    line.said.insert(data.draw(st.integers(0, len(line.said))), f"{greeting}{name} here.")
    found = names_found(talk, talk.names)
    assert found.get(str(line.speaker)) == name, (
        f"N2: {line.speaker}, who says '{greeting}{name} here.', is not recognised by the name: "
        f"{found}"
    )


@given(data=st.data(), talk=introduced)
def test_speakers_who_give_their_own_names_are_not_recognised_by_one_anothers(
    data: st.DataObject, talk: Talk
) -> None:
    announced = data.draw(announcements([*talk.names.values(), *OUTSIDERS]))
    names = list(talk.names.values())
    step = data.draw(st.integers(1, len(names) - 1))
    wrong = dict(zip(talk.names, [*names[step:], *names[:step]], strict=True))
    found = names_found(talk, wrong, announced)
    assert found == {}, (
        f"N2: speakers who say that they are {talk.names}, and to whom the reply gives {wrong}, "
        f"are recognised as {found}"
    )


# N3: a name that owns what follows.


@given(data=st.data(), talk=talks())
def test_who_says_whose_producer_they_are_gives_nobody_that_name(
    data: st.DataObject, talk: Talk
) -> None:
    line = data.draw(st.sampled_from([line for line in talk.lines if line.speaker]))
    speaker, name = data.draw(st.sampled_from(list(talk.names.items())))
    form = data.draw(st.sampled_from(SOMEONES_OWN[talk.script]))
    line.said.insert(data.draw(st.integers(0, len(line.said))), form.format(name=name))
    found = names_found(talk, {speaker: name})
    assert found == {}, (
        f"N3: {line.speaker} says {line.said}, nothing else is said of {name}, and the name is "
        f"given: {found}"
    )


@given(data=st.data(), talk=talks(), times=st.integers(2, 3))
def test_who_says_again_whose_producer_they_are_gives_nobody_that_name(
    data: st.DataObject, talk: Talk, times: int
) -> None:
    sayer, other = data.draw(st.permutations(list(talk.names)))[:2]
    form = data.draw(st.sampled_from(SOMEONES_OWN[talk.script]))
    speaker = data.draw(st.sampled_from([sayer, other]))
    lines = [
        Line(speaker=sayer, said=[form.format(name=talk.names[speaker])]),
        Line(speaker=other, said=AT_LENGTH[talk.script]),
    ] * times
    told = talk.model_copy(update={"lines": lines})
    found = names_found(told, {speaker: talk.names[speaker]})
    assert found == {}, (
        f"N3: {sayer} says {lines[0].said} {times} times and {other} speaks next, nothing else is "
        f"said of {talk.names[speaker]}, and the name is given: {found}"
    )


@given(data=st.data(), talk=introduced)
def test_a_name_that_the_reply_gives_with_runs_of_white_space_is_shown_on_one_line(
    data: st.DataObject, talk: Talk
) -> None:
    spaces = st.sampled_from(["  ", "\n", " \t ", "\n\n  ", "\u3000"])
    spaced = {
        speaker: data.draw(spaces).join(["", *name.split(), ""])
        for speaker, name in talk.names.items()
    }
    found = names_found(talk, spaced)
    assert found == talk.names, (
        f"N1: names that the reply gives as {spaced} are not put on one line, but shown as {found}"
    )


# Every word of a name is said or told.

# Names of two words, for judgments of which word of them stands where.
IN_TWO_WORDS = [tuple(name.split()) for name in NAMES_IN_LETTERS if len(name.split()) == 2]


@given(data=st.data(), talk=talks(), words=st.sampled_from(IN_TWO_WORDS))
def test_a_name_of_which_a_word_is_neither_said_nor_told_is_not_recognised(
    data: st.DataObject, talk: Talk, words: tuple[str, str]
) -> None:
    first, last = data.draw(st.permutations(words))
    speaker = data.draw(st.sampled_from(list(talk.names)))
    told = talk.model_copy(update={"names": {speaker: first}})
    told = data.draw(introducing(told, [speaker]))
    line = data.draw(st.sampled_from(told.lines))
    elsewhere = [f"({last} laughs)", f"[{last}]", f"{last}ova", f"Mc{last}", "nobody"]
    line.said.append(data.draw(st.sampled_from(elsewhere)))
    announced = data.draw(announced_with([f"{last}son", f"Mc{last}"]))
    found = names_found(told, {speaker: " ".join(words)}, announced)
    assert found == {}, (
        f"N1: {speaker} says that they are {first}, {last} is neither said nor told as a word, and "
        f"{' '.join(words)} is recognised: {found}"
    )


@given(data=st.data(), talk=talks(), words=st.sampled_from(IN_TWO_WORDS))
def test_a_name_of_which_one_word_is_said_and_the_other_said_elsewhere_or_told_is_recognised(
    data: st.DataObject, talk: Talk, words: tuple[str, str]
) -> None:
    first, last = data.draw(st.permutations(words))
    speaker, other = data.draw(st.permutations(list(talk.names)))[:2]
    told = talk.model_copy(update={"names": {speaker: first}})
    told = data.draw(introducing(told, [speaker]))
    announced = data.draw(announced_with([last]))
    if data.draw(st.booleans()):
        line = data.draw(st.sampled_from([line for line in told.lines if line.speaker == other]))
        line.said.insert(1, f"We read {last} again.")
        announced = UNANNOUNCED
    found = names_found(told, {speaker: " ".join(words)}, announced)
    assert found == {speaker: " ".join(words)}, (
        f"N1: {speaker} says that they are {first}, {last} is said or told besides, and "
        f"{' '.join(words)} is not recognised: {found}"
    )


# The last speaker without a name that is borne out.


@st.composite
def all_but_one(draw: st.DrawFn, talk: Talk) -> tuple[Talk, SpeakerId]:
    # The talk, in which all speakers but one say their own names, and that one.
    last = draw(st.sampled_from(list(talk.names)))
    return draw(introducing(talk, [each for each in talk.names if each != last])), last


@given(data=st.data(), spoken=talks().flatmap(all_but_one))
def test_the_one_speaker_left_is_recognised_by_an_announced_name(
    data: st.DataObject, spoken: tuple[Talk, SpeakerId]
) -> None:
    talk, last = spoken
    announced = data.draw(announced_with(talk.names.values()))
    found = names_found(talk, talk.names, announced)
    assert found == talk.names, (
        f"N2: all speakers but {last} say that they are {talk.names}, the recording is announced "
        f"with every name, and not all are recognised: {found}"
    )


@given(data=st.data(), spoken=talks().flatmap(all_but_one))
def test_the_one_speaker_left_who_says_what_they_are_is_recognised_by_an_announced_name(
    data: st.DataObject, spoken: tuple[Talk, SpeakerId]
) -> None:
    talk, last = spoken
    told = talk.model_copy(deep=True)
    line = data.draw(st.sampled_from([line for line in told.lines if line.speaker == last]))
    remark = data.draw(st.sampled_from(["I'm Irish.", "I am American and proud of it.", "I'm so."]))
    line.said.insert(data.draw(st.integers(0, len(line.said))), remark)
    found = names_found(told, talk.names, data.draw(announced_with(talk.names.values())))
    assert found == talk.names, (
        f"N2: {last}, who says {remark!r}, and no name, is left over, the recording is announced "
        f"with every name, and not all are recognised: {found}"
    )


class Left(StrEnum):
    UNANNOUNCED = "the name is only said of someone, and the recording not announced with it"
    SAYING_IT = "who is left says the name of someone"
    SAYING_ANOTHER = "who is left says another name as their own"
    GREETING_WITH_ANOTHER = "who is left says another name as their own after a greeting"
    ONE_OF_TWO = "another speaker is given no name"


# How the name of one of them is given as a speaker's own.
OTHERS_NAME = {
    Left.SAYING_ANOTHER: ("I'm {}.", "I am {}.", "My name is {}."),
    Left.GREETING_WITH_ANOTHER: ("Hey, it's {}.", "Hello all, this is {}."),
}


@pytest.mark.parametrize("case", list(Left))
@given(data=st.data(), spoken=talks().flatmap(all_but_one))
def test_the_one_speaker_left_is_not_recognised_where_the_rule_does_not_hold(
    data: st.DataObject, spoken: tuple[Talk, SpeakerId], case: Left
) -> None:
    talk, last = spoken
    told, names = talk.model_copy(deep=True), dict(talk.names)
    line = data.draw(st.sampled_from([line for line in told.lines if line.speaker == last]))
    place = data.draw(st.integers(0, len(line.said)))
    announced = list(names.values())
    match case:
        case Left.UNANNOUNCED:
            announced.remove(names[last])
            others = [other for other in told.lines if other.speaker not in (last, None)]
            form = data.draw(st.sampled_from(OF_SOMEONE[talk.script]))
            data.draw(st.sampled_from(others)).said.insert(0, form.format(name=names[last]))
        case Left.SAYING_IT:
            form = data.draw(st.sampled_from(OF_SOMEONE[talk.script]))
            line.said.insert(place, form.format(name=names[last]))
        case Left.SAYING_ANOTHER | Left.GREETING_WITH_ANOTHER:
            form = data.draw(st.sampled_from(OTHERS_NAME[case]))
            line.said.insert(place, form.format(data.draw(st.sampled_from(STRANGERS))))
        case Left.ONE_OF_TWO:
            names.pop(data.draw(st.sampled_from([each for each in names if each != last])))
    found = names_found(told, names, data.draw(announced_with(announced)))
    assert last not in found, (
        f"N2: {last}, the one speaker who does not say who they are, is recognised though {case}: "
        f"{found}"
    )


@pytest.mark.parametrize("name", ["Łukasz Nowak", "Иван Петров", "Zoë Ørsted", "Mary O'Hara"])
@given(data=st.data(), spoken=talks().flatmap(all_but_one))
def test_the_one_speaker_left_who_says_another_name_of_any_letters_is_not_recognised(
    data: st.DataObject, spoken: tuple[Talk, SpeakerId], name: str
) -> None:
    talk, last = spoken
    assume(not any(set(name.split()) & set(each.split()) for each in talk.names.values()))
    told = talk.model_copy(deep=True)
    line = data.draw(st.sampled_from([line for line in told.lines if line.speaker == last]))
    form = data.draw(st.sampled_from(OTHERS_NAME[Left.SAYING_ANOTHER]))
    line.said.insert(data.draw(st.integers(0, len(line.said))), form.format(name))
    found = names_found(told, talk.names, data.draw(announced_with(talk.names.values())))
    assert last not in found, (
        f"N2: {last}, who says that they are {name}, is recognised by another name: {found}"
    )


# Beside N1 to N3: nothing said, nobody named.


@given(data=st.data(), talk=talks())
def test_where_nothing_is_said_of_the_names_announced_nobody_is_named(
    data: st.DataObject, talk: Talk
) -> None:
    announced = data.draw(announced_with(talk.names.values()))
    found = names_found(talk, talk.names, announced)
    assert found == {}, (
        f"speakers of whom nothing that is said tells who they are, and to whom the reply gives "
        f"the names the recording is announced with, {talk.names}, are recognised as {found}"
    )


# N10: entries of a reply that name nobody.


@given(data=st.data(), talk=introduced)
def test_an_entry_for_a_speaker_who_does_not_exist_spoils_nothing(
    data: st.DataObject, talk: Talk
) -> None:
    strangers = [voice for voice in [*VOICES, "speaker_8", "Ann", ""] if voice not in talk.names]
    entries = st.builds(
        NamedVoice,
        speaker=st.sampled_from(strangers),
        told_by=st.none() | st.text(max_size=8),
        who=st.sampled_from([*talk.names.values(), *OUTSIDERS, *NO_NAMES]),
    )
    voices = [*reply(talk.names).voices, *data.draw(st.lists(entries, min_size=1, max_size=4))]
    found = recognised(
        talk.utterances(), UNANNOUNCED, VoiceNames(voices=data.draw(st.permutations(voices)))
    )
    assert found == talk.names, (
        f"N10: speakers who say that they are {talk.names} are recognised as {found} with entries "
        f"in the reply for speakers that do not exist: {voices}"
    )


@given(data=st.data(), talk=introduced)
def test_an_entry_without_a_name_spoils_nothing_for_the_others(
    data: st.DataObject, talk: Talk
) -> None:
    nameless = data.draw(st.sets(st.sampled_from(list(talk.names)), min_size=1))
    entries = [
        NamedVoice(speaker=speaker, who=data.draw(st.sampled_from([None, *NO_NAMES])))
        for speaker in nameless
    ]
    others = {speaker: name for speaker, name in talk.names.items() if speaker not in nameless}
    voices = data.draw(st.permutations([*reply(others).voices, *entries]))
    found = recognised(talk.utterances(), UNANNOUNCED, VoiceNames(voices=voices))
    assert found == others, (
        f"N10: speakers who say that they are {others} are recognised as {found} with entries in "
        f"the reply without names: {entries}"
    )
