import json
import os
import subprocess
import sys

import pytest
from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st
from pydantic import TypeAdapter

from infonium.announcement import Announcement
from infonium.document import SpeakerId
from infonium.speakers.names import VoiceNames, recognised
from infonium.transcript import Utterance
from tests.talks import (
    NAMES_IN_CHINESE,
    NAMES_IN_LETTERS,
    OF_SOMEONE,
    OUTSIDERS,
    TELLING_NOTHING,
    UNANNOUNCED,
    Line,
    Talk,
    announcements,
    called_at_the_end,
    changes,
    gossip,
    introduced,
    introducing,
    names_found,
    replies,
    reply,
    talks,
)
from tests.voices import Script

# The judgments of N5 to N7: what is a name that is said in a recording, and what is not.


# N5: what captions put in brackets.

WIDE = "\N{FULLWIDTH LEFT PARENTHESIS}{}\N{FULLWIDTH RIGHT PARENTHESIS}"
ASIDES = {
    Script.SPACED: ("({name} chuckles)", "[I'm {name}.]", "(Thanks, {name}.)", "[Music]"),
    Script.UNSPACED: (WIDE.format("{name}笑"), WIDE.format("我是{name}"), "[音乐]", "({name}笑)"),
}


@st.composite
def asides(draw: st.DrawFn, talk: Talk) -> str:
    form = draw(st.sampled_from(ASIDES[talk.script]))
    return form.format(name=draw(st.sampled_from(list(talk.names.values()))))


def same_found(plain: list[Utterance], bracketed: list[Utterance], voices: VoiceNames) -> None:
    found, expected = (recognised(said, UNANNOUNCED, voices) for said in (bracketed, plain))
    assert found == expected, (
        f"N5: without what captions put in brackets {expected} are recognised, and with it "
        f"{found}: {[(spoken.speaker, spoken.text) for spoken in bracketed]}"
    )


@given(data=st.data(), talk=introduced.flatmap(gossip))
def test_what_captions_put_in_brackets_between_sentences_counts_for_nothing(
    data: st.DataObject, talk: Talk
) -> None:
    told = talk.model_copy(deep=True)
    for line in told.lines:
        for aside in data.draw(st.lists(asides(talk), max_size=2)):
            line.said.insert(data.draw(st.integers(0, len(line.said))), aside)
    same_found(talk.utterances(), told.utterances(), data.draw(replies(talk)))


# Talks in which every name is written in the script that the talk is in, or stands in Chinese.
in_one_script = st.one_of(
    talks(names=NAMES_IN_LETTERS, languages=st.just(Script.SPACED)),
    talks(languages=st.just(Script.UNSPACED)),
)


@given(data=st.data(), talk=in_one_script)
def test_what_captions_put_in_brackets_between_two_words_counts_for_nothing(
    data: st.DataObject, talk: Talk
) -> None:
    told = data.draw(introducing(talk, list(talk.names)))
    bracketed = told.utterances()
    numbers = st.sets(st.sampled_from(range(len(bracketed))), min_size=1, max_size=3)
    for number in data.draw(numbers):
        words = bracketed[number].text.split(" ")
        words.insert(data.draw(st.integers(0, len(words))), data.draw(asides(told)))
        bracketed[number] = bracketed[number].model_copy(update={"text": " ".join(words)})
    same_found(told.utterances(), bracketed, reply(told.names))


@given(data=st.data(), talk=talks(names=NAMES_IN_CHINESE, languages=st.just(Script.SPACED)))
def test_what_captions_put_in_brackets_before_a_name_in_chinese_in_english_counts_for_nothing(
    data: st.DataObject, talk: Talk
) -> None:
    told = data.draw(introducing(talk, list(talk.names)))
    bracketed = told.model_copy(deep=True)
    for line in bracketed.lines:
        for name in talk.names.values():
            line.said = [sentence.replace(name, f"[Music] {name}") for sentence in line.said]
    same_found(told.utterances(), bracketed.utterances(), reply(talk.names))


@given(data=st.data(), talk=talks().filter(changes))
def test_a_caption_that_is_all_in_brackets_is_nobodys_turn(data: st.DataObject, talk: Talk) -> None:
    place = data.draw(st.sampled_from(changes(talk)))
    called = str(talk.lines[place + 1].speaker)
    told = data.draw(called_at_the_end(talk, talk.names[called], place))
    plain = told.utterances()
    aside = Line(speaker=data.draw(st.sampled_from([None, *talk.names])), said=["[Music]"])
    told.lines.insert(place + 1, aside)
    same_found(plain, told.utterances(), reply({called: talk.names[called]}))


# N6: names as they are written.

# Names, and words that are none of theirs though they hold the same letters.
NOT_SAID = {
    "Will Ford": ("will",),
    "May Lee": ("may",),
    "Mark Hill": ("mark",),
    "Ana": ("semana", "Canada", "Anatomy"),
    "Jos": ("José", "Josés"),
    "Zoë": ("Zoëlle",),
    "Анна": ("Аннам", "Саванна"),
}
named_as_words = talks(names=tuple(NOT_SAID), languages=st.just(Script.SPACED))


@given(
    data=st.data(),
    talk=named_as_words.flatmap(lambda talk: introducing(talk, list(talk.names))),
    often=st.integers(1, 12),
)
def test_a_word_that_holds_a_names_letters_is_not_the_name(
    data: st.DataObject, talk: Talk, often: int
) -> None:
    words = [word for name in talk.names.values() for word in NOT_SAID[name]]
    for line in talk.lines:
        word = data.draw(st.sampled_from(words))
        line.said.insert(
            data.draw(st.integers(0, len(line.said))), f"And so {word} it is. " * often
        )
    found = names_found(talk, talk.names)
    assert found == talk.names, (
        f"N6: speakers who say that they are {talk.names}, and often say {words}, are recognised "
        f"as {found}"
    )


@given(data=st.data(), talk=named_as_words.filter(changes))
def test_who_is_called_by_a_longer_word_is_not_called_by_the_name_in_it(
    data: st.DataObject, talk: Talk
) -> None:
    place = data.draw(st.sampled_from(changes(talk)))
    called = str(talk.lines[place + 1].speaker)
    name = data.draw(st.sampled_from(["Ana", "Jos", "Zoë", "Åsa", "Анна", "Hugo"]))
    before, after = data.draw(
        st.sampled_from([("", "é"), ("", "lle"), ("", "ова"), ("", "ñ"), ("Mc", ""), ("É", "")])
    )
    told = data.draw(called_at_the_end(talk, f"{before}{name}{after}", place))
    found = names_found(told, {called: name})
    assert found == {}, (
        f"N6: {called} speaks next after {told.lines[place].said[-1]!r}, and is recognised as "
        f"{name}: {found}"
    )


@given(
    data=st.data(),
    talk=talks(
        names=tuple(name for name in NAMES_IN_LETTERS if " " in name),
        languages=st.just(Script.SPACED),
    ).flatmap(lambda talk: introducing(talk, list(talk.names))),
    often=st.integers(1, 12),
)
def test_who_has_the_first_name_of_a_speaker_and_another_after_it_is_someone_else(
    data: st.DataObject, talk: Talk, often: int
) -> None:
    for line in talk.lines:
        first = data.draw(st.sampled_from(list(talk.names.values()))).split()[0]
        another = data.draw(st.sampled_from([f"{first} Marsh", f"{first} Маркова"]))
        said = f"We spoke of {another} then, and it was late. " * often
        line.said.insert(data.draw(st.integers(0, len(line.said))), said)
    found = names_found(talk, talk.names)
    assert found == talk.names, (
        f"N6: speakers who say that they are {talk.names}, and often speak of others who share "
        f"their first names alone, are recognised as {found}"
    )


@given(
    data=st.data(),
    talk=talks(
        names=("Ann Lee", "Boris Lee", "Celia Lee", "Zoë Lee"), languages=st.just(Script.SPACED)
    ).flatmap(lambda talk: introducing(talk, list(talk.names))),
    often=st.integers(1, 12),
)
def test_a_word_that_speakers_names_share_is_none_of_theirs(
    data: st.DataObject, talk: Talk, often: int
) -> None:
    for line in talk.lines:
        line.said.insert(data.draw(st.integers(0, len(line.said))), "And so Lee agreed. " * often)
    found = names_found(talk, talk.names)
    assert found == talk.names, (
        f"N6: speakers who say that they are {talk.names}, and often say the word that their "
        f"names share, are recognised as {found}"
    )


# What a fresh interpreter runs: the recordings it is given, recognised.
RECOGNISER = """
import json, sys
from pydantic import TypeAdapter
from infonium.announcement import Announcement
from infonium.speakers.names import VoiceNames, recognised
from infonium.transcript import Utterance
recordings = TypeAdapter(list[tuple[list[Utterance], Announcement, VoiceNames]])
given = recordings.validate_json(sys.stdin.read())
print(json.dumps([recognised(*recording) for recording in given]))
"""
RECORDINGS = TypeAdapter(list[tuple[list[Utterance], Announcement, VoiceNames]])
HASH_SEEDS = ("0", "1", "2", "3")


def test_the_names_found_are_the_same_whatever_the_hash_seed() -> None:
    recordings: list[tuple[list[Utterance], Announcement, VoiceNames]] = []

    @settings(
        max_examples=200,
        database=None,
        phases=[Phase.generate],
        suppress_health_check=list(HealthCheck),
    )
    @given(data=st.data(), talk=st.one_of(introduced.flatmap(gossip), talks().flatmap(gossip)))
    def collect(data: st.DataObject, talk: Talk) -> None:
        announced = data.draw(announcements([*talk.names.values(), *OUTSIDERS]))
        recordings.append((talk.utterances(), announced, data.draw(replies(talk))))

    collect()
    found: dict[str, list[dict[SpeakerId, str]]] = {
        seed: json.loads(
            subprocess.run(
                [sys.executable, "-c", RECOGNISER],
                input=RECORDINGS.dump_json(recordings).decode(),
                env={**os.environ, "PYTHONHASHSEED": seed},
                capture_output=True,
                text=True,
                check=True,
            ).stdout
        )
        for seed in HASH_SEEDS
    }
    assert any(found[HASH_SEEDS[0]]), "no name is recognised in any of the recordings"
    for seed in HASH_SEEDS[1:]:
        differing = [
            (recording, one, other)
            for recording, one, other in zip(
                recordings, found[HASH_SEEDS[0]], found[seed], strict=True
            )
            if one != other
        ]
        assert not differing, (
            f"N6: by the hash seeds {HASH_SEEDS[0]} and {seed} other names are recognised of the "
            f"same recording: {differing[0]}"
        )


english = talks(names=NAMES_IN_LETTERS, languages=st.just(Script.SPACED))


@given(
    data=st.data(),
    talk=english.flatmap(lambda talk: introducing(talk, list(talk.names))),
    often=st.integers(1, 12),
)
def test_what_tells_nothing_takes_no_name_from_the_one_who_gives_it_as_their_own(
    data: st.DataObject, talk: Talk, often: int
) -> None:
    for line in talk.lines:
        if line.speaker:
            form = data.draw(st.sampled_from(TELLING_NOTHING))
            said = [form.format(name=talk.names[line.speaker])] * often
            place = data.draw(st.integers(0, len(line.said)))
            line.said[place:place] = said
    found = names_found(talk, talk.names)
    assert found == talk.names, (
        f"N6: speakers who say that they are {talk.names}, and {often} times in each turn say "
        f'"this is" or "it\'s" and their name, or a show\'s that holds it, are recognised as '
        f"{found}"
    )


@given(data=st.data(), talk=english, often=st.integers(1, 5))
def test_what_tells_nothing_gives_nobody_a_name(
    data: st.DataObject, talk: Talk, often: int
) -> None:
    name = data.draw(st.sampled_from(list(talk.names.values())))
    for line in talk.lines:
        form = data.draw(st.sampled_from(TELLING_NOTHING)).format(name=name)
        line.said[len(line.said) :] = [form] * data.draw(st.integers(0, often))
    given_to = data.draw(st.sampled_from(list(talk.names)))
    found = names_found(talk, {given_to: name})
    assert found == {}, (
        f'N6: of {name} nothing is said but "this is" or "it\'s" and the name, or a show\'s name '
        f"that holds it, and the name, which the reply gives to {given_to}, is recognised: {found}"
    )


# N7: what everybody says of everybody.


@st.composite
def remarks(draw: st.DrawFn, script: Script, names: list[str]) -> str:
    # A remark about everyone of the names given, in any order, in one sentence or in one for each.
    of_all = draw(st.permutations(names))
    of_someone = draw(st.sampled_from(OF_SOMEONE[script]))
    forms = {
        Script.SPACED: [
            f"This discussion concerns {', '.join(of_all[:-1])} and {of_all[-1]}.",
            f"We shall hear of {', '.join(of_all)}, and of others.",
        ],
        Script.UNSPACED: [f"这次要谈{'、'.join(of_all)}。"],
    }
    one_by_one = script.value.join(of_someone.format(name=name) for name in of_all)
    return draw(st.sampled_from([*forms[script], one_by_one]))


@pytest.mark.parametrize("often", [1, 2])
@given(data=st.data(), talk=introduced)
def test_the_same_remarks_about_everybody_by_everybody_change_no_name(
    data: st.DataObject, talk: Talk, often: int
) -> None:
    remark = data.draw(remarks(talk.script, list(talk.names.values())))
    told = talk.model_copy(deep=True)
    for speaker in talk.names:
        line = data.draw(st.sampled_from([line for line in told.lines if line.speaker == speaker]))
        place = data.draw(st.integers(0, len(line.said)))
        line.said[place:place] = [remark] * often
    found = names_found(told, talk.names)
    assert found == talk.names, (
        f"N7: speakers who say that they are {talk.names} are recognised as {found} once each of "
        f"them says {often} times: {remark!r}"
    )
