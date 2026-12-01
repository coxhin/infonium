from collections import Counter
from collections.abc import Callable, Sequence
from itertools import pairwise
from typing import Any

import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from infonium.document import SpeakerId
from infonium.speakers.turns import SpeakerTurn, VoiceTurn, floor_turns, speaker_turns
from tests.voices import (
    HALF_SECOND,
    THIRTY_SECONDS,
    TICKS,
    TWO_SECONDS,
    UNHELD,
    VOICES,
    Cast,
    Interrupted,
    casts,
    holders,
    interrupted,
    reports,
    successions,
    voice_turn,
)

# The judgments of T1 to T3: who holds the floor of a recording, of the turns that an engine
# reports, and whose turns its speakers' are.


def speaking(report: list[VoiceTurn], start: float, end: float) -> set[SpeakerId]:
    # Who speaks from one moment to another between which no turn begins or ends.
    return {turn.speaker for turn in report if turn.start <= start and end <= turn.end}


def stretches_of(report: list[VoiceTurn]) -> list[tuple[float, float]]:
    # The time from a recording's first turn to its last, cut where any turn begins or ends.
    edges = {moment for turn in report for moment in (turn.start, turn.end)}
    return list(pairwise(sorted(edges)))


def alone(report: list[VoiceTurn]) -> list[VoiceTurn]:
    # The stretches, as long as they are, in which one voice speaks and no other does.
    found: list[VoiceTurn] = []
    for start, end in stretches_of(report):
        voices = speaking(report, start, end)
        if len(voices) == 1:
            [voice] = voices
            if found and (found[-1].speaker, found[-1].end) == (voice, start):
                start = found.pop().start
            found.append(VoiceTurn(speaker=voice, start=start, end=end))
    return found


def held_for(turns: Sequence[VoiceTurn]) -> Counter[SpeakerId]:
    # How long each voice holds the floor, in ticks.
    held = Counter[SpeakerId]()
    for turn in turns:
        held[turn.speaker] += round((turn.end - turn.start) * TICKS)
    return held


def speakers_by_rule(held: Counter[SpeakerId], spoken: int) -> set[SpeakerId]:
    return {
        voice for voice, ticks in held.items() if ticks >= THIRTY_SECONDS or 10 * ticks >= spoken
    }


# T1: who holds the floor.


@given(report=reports())
def test_one_voice_at_a_time_holds_the_floor_in_time_order(report: list[VoiceTurn]) -> None:
    floor = floor_turns(report)
    overlapping = [(one, after) for one, after in pairwise(floor) if one.end > after.start]
    assert not overlapping, (
        "T1: two voices hold the floor at a time, or one takes it before the one listed before "
        f"it has left it: {overlapping}"
    )


@given(report=reports())
def test_no_voice_that_the_report_does_not_hold_holds_the_floor(report: list[VoiceTurn]) -> None:
    strangers = {turn.speaker for turn in floor_turns(report)} - {turn.speaker for turn in report}
    assert not strangers, f"T1: voices that the report does not hold have the floor: {strangers}"


@given(report=reports())
def test_the_floor_is_held_where_a_voice_speaks_or_between_two_stretches_of_its_holder(
    report: list[VoiceTurn],
) -> None:
    for turn in floor_turns(report):
        own = [spoken for spoken in report if spoken.speaker == turn.speaker]
        edges = {turn.start, turn.end, *(edge for pair in stretches_of(report) for edge in pair)}
        inside = sorted(moment for moment in edges if turn.start <= moment <= turn.end)
        for start, end in pairwise(inside):
            before = any(turn.start < spoken.end and spoken.start < start for spoken in own)
            after = any(end < spoken.end and spoken.start < turn.end for spoken in own)
            assert speaking(report, start, end) or (before and after), (
                f"T1: {turn.speaker} holds the floor from {start} to {end}, where no voice "
                "speaks, and not between two stretches in which it speaks"
            )


@given(report=reports())
def test_a_voice_that_speaks_alone_for_half_a_second_or_more_holds_the_floor(
    report: list[VoiceTurn],
) -> None:
    floor = floor_turns(report)
    for turn in alone(report):
        if (turn.end - turn.start) * TICKS >= HALF_SECOND:
            found = holders(floor, turn.start, turn.end)
            assert found == {turn.speaker}, (
                f"T1: {turn.speaker} alone speaks from {turn.start} to {turn.end}, longer than "
                f"any interruption, and the floor is held by {found}"
            )


@given(report=successions())
def test_a_voice_that_speaks_alone_and_interrupts_nobody_holds_the_floor(
    report: list[VoiceTurn],
) -> None:
    floor = floor_turns(report)
    for turn in report:
        found = holders(floor, turn.start, turn.end)
        assert found == {turn.speaker}, (
            f"T1: {turn.speaker} alone speaks from {turn.start} to {turn.end}, between two voices "
            f"or for half a second or more, and the floor is held by {found}"
        )


@pytest.mark.parametrize("turns_of", [floor_turns, speaker_turns])
@given(data=st.data(), report=st.one_of(reports(), successions()))
def test_the_order_of_a_report_changes_nothing(
    turns_of: Callable[[list[VoiceTurn]], Any], data: st.DataObject, report: list[VoiceTurn]
) -> None:
    reordered = data.draw(st.permutations(report))
    assert turns_of(reordered) == turns_of(report), (
        f"T1: the turns that {turns_of.__name__} gives depend on the order in which they are "
        f"reported: {reordered}"
    )


@given(report=reports())
def test_where_voices_speak_at_once_the_one_that_has_the_floor_keeps_it(
    report: list[VoiceTurn],
) -> None:
    floor = floor_turns(report)
    for (start, end), (_, later) in pairwise(stretches_of(report)):
        for holder in holders(floor, start, end) & speaking(report, end, later):
            found = holders(floor, end, later)
            assert found == {holder}, (
                f"T1: {holder} has the floor until {end}, speaks on until {later}, and does not "
                f"keep it: it is held by {found}"
            )


@st.composite
def ends_among_others(draw: st.DrawFn) -> tuple[list[VoiceTurn], int, VoiceTurn]:
    # A voice that has the floor until it ends its turn, or none, and two to four others that speak
    # then and for half a second more or longer, no two of them equally long in all; the moment,
    # and the turn of the one who speaks longest.
    ends = draw(st.sampled_from([0, *range(16, 80)]))
    first, *others = draw(st.permutations(VOICES))
    turns = [
        voice_turn(
            voice,
            draw(st.integers(min(ends, 1), ends)),
            ends + HALF_SECOND + draw(st.integers(0, 80)),
        )
        for voice in others[: draw(st.integers(2, 4))]
    ]
    assume(len({turn.end - turn.start for turn in turns}) == len(turns))
    report = [*turns, *([voice_turn(first, 0, ends)] if ends else [])]
    return draw(st.permutations(report)), ends, max(turns, key=lambda turn: turn.end - turn.start)


@given(spoken=ends_among_others())
def test_where_the_one_that_has_the_floor_falls_silent_the_one_that_speaks_longest_takes_it(
    spoken: tuple[list[VoiceTurn], int, VoiceTurn],
) -> None:
    report, ends, longest = spoken
    found = holders(floor_turns(report), ends / TICKS, longest.end)
    assert found == {longest.speaker}, (
        f"T1: of several voices that speak when the floor is free, at {ends / TICKS}, the one of "
        f"the longest turn, {longest}, does not take it: it is held by {found}"
    )


# T2: interruptions.


@given(spoken=interrupted())
def test_an_interruption_of_under_half_a_second_leaves_the_floor_with_the_voice_interrupted(
    spoken: Interrupted,
) -> None:
    floor = floor_turns(spoken.report)
    for interruption, voice in spoken.interruptions:
        found = holders(floor, interruption.start, interruption.end)
        assert found == {voice}, (
            f"T2: from {interruption.start} to {interruption.end}, for under half a second, "
            f"{interruption.speaker} speaks between two stretches of {voice}, which does not keep "
            f"the floor: it is held by {found}"
        )


@given(report=successions())
@example(
    report=[
        voice_turn(VOICES[0], 0, 16),
        voice_turn(VOICES[1], 16, 16 + HALF_SECOND),
        voice_turn(VOICES[0], 16 + HALF_SECOND, 40),
    ]
)
def test_an_interruption_of_half_a_second_or_more_takes_the_floor(report: list[VoiceTurn]) -> None:
    floor = floor_turns(report)
    for before, turn, after in zip(report, report[1:], report[2:], strict=False):
        if before.speaker == after.speaker:
            found = holders(floor, turn.start, turn.end)
            assert found == {turn.speaker}, (
                f"T2: from {turn.start} to {turn.end}, for half a second or more, {turn.speaker} "
                f"speaks between two stretches of {before.speaker} and does not take the floor: "
                f"it is held by {found}"
            )


# T3: whose turns the speakers' are.


@st.composite
def shares_of_the_floor(draw: st.DrawFn) -> list[VoiceTurn]:
    # Two to eight voices that hold the floor for half a second to seven minutes in all, about
    # thirty seconds often, each in one to three stretches that follow one another without a
    # silence. No voice holds it for a tenth of the time to the tick.
    totals = draw(
        st.lists(
            st.one_of(
                st.integers(HALF_SECOND, 160),
                st.integers(THIRTY_SECONDS - 1, THIRTY_SECONDS + 1),
                st.integers(THIRTY_SECONDS, 14 * THIRTY_SECONDS),
            ),
            min_size=2,
            max_size=len(VOICES),
        )
    )
    assume(all(10 * held != sum(totals) for held in totals))
    parts = [
        (voice, held // rounds + (held % rounds if part == 0 else 0))
        for voice, held in zip(VOICES, totals, strict=False)
        for rounds in [min(draw(st.integers(1, 3)), held // HALF_SECOND)]
        for part in range(rounds)
    ]
    floor: list[VoiceTurn] = []
    at = 0
    for voice, ticks in draw(st.permutations(parts)):
        floor.append(voice_turn(voice, at, at + ticks))
        at += ticks
    return floor


def taken_in_turn(*held: int) -> list[VoiceTurn]:
    # Voices that hold the floor one after another, each for so many ticks.
    ends = [sum(held[: number + 1]) for number in range(len(held))]
    return [
        voice_turn(voice, end - ticks, end)
        for voice, ticks, end in zip(VOICES, held, ends, strict=False)
    ]


@given(report=shares_of_the_floor())
@example(report=taken_in_turn(200 * TICKS, 200 * TICKS, THIRTY_SECONDS))
@example(report=taken_in_turn(200 * TICKS, 200 * TICKS, THIRTY_SECONDS - 1))
@example(report=taken_in_turn(18 * TICKS, 18 * TICKS, 4 * TICKS))
@example(report=taken_in_turn(18 * TICKS, 18 * TICKS, 4 * TICKS - 1))
def test_a_voice_is_a_speakers_by_thirty_seconds_of_the_floor_or_a_tenth_of_what_is_spoken(
    report: list[VoiceTurn],
) -> None:
    held = held_for(report)
    speakers = speakers_by_rule(held, held.total())
    assume(len(speakers) > 1)
    found = {turn.speaker for turn in speaker_turns(report)} - {None}
    assert found == speakers, (
        "T3: not every voice that holds the floor for 30 seconds in all or for a tenth of what "
        f"is spoken, and no other, is a speaker's: {found} of {held}, in sixteenths of a second"
    )


@given(report=reports())
def test_a_voice_is_a_speakers_by_the_floor_it_holds_however_long_it_speaks(
    report: list[VoiceTurn],
) -> None:
    held = held_for(floor_turns(report))
    spoken = sum(
        round((end - start) * TICKS)
        for start, end in stretches_of(report)
        if speaking(report, start, end)
    )
    speakers = speakers_by_rule(held, held.total())
    # What is spoken is taken with the silences that a voice keeps the floor through or without
    # them, which a share of a tenth may be told by; and not at a tenth to the tick.
    assume(speakers == speakers_by_rule(held, spoken))
    assume(all(10 * ticks not in (held.total(), spoken) for ticks in held.values()))
    found = {turn.speaker for turn in speaker_turns(report)} - {None}
    assert found == (speakers if len(speakers) > 1 else set()), (
        f"T3: {found} are the speakers of a recording whose voices hold the floor for {held} "
        "sixteenths of a second, not those of them that hold it for 30 seconds or a tenth"
    )


@st.composite
def one_speaker_at_most(draw: st.DrawFn) -> list[VoiceTurn]:
    # Nobody who speaks, one voice alone, or one that holds the floor for all but less than a
    # tenth of the time and less than 30 seconds, in which up to six others do.
    if draw(st.booleans()):
        return [turn for turn in draw(reports()) if turn.speaker == VOICES[0]]
    others = draw(st.lists(st.integers(HALF_SECOND, 5 * TICKS), min_size=1, max_size=6))
    long = 10 * max(others) + draw(st.integers(0, THIRTY_SECONDS))
    place = draw(st.integers(0, len(others)))
    return taken_in_turn(*others[:place], long, *others[place:])


@given(report=one_speaker_at_most())
def test_a_recording_of_fewer_than_two_speakers_has_no_speaker_turns(
    report: list[VoiceTurn],
) -> None:
    turns = speaker_turns(report)
    assert turns == [], (
        f"T3: a recording with fewer than two speakers is given speaker turns: {turns}"
    )


@given(cast=casts())
def test_the_turns_of_speakers_are_theirs(cast: Cast) -> None:
    turns = speaker_turns(cast.floor)
    for stretch in cast.floor:
        if stretch.speaker in cast.speakers:
            found = holders(turns, stretch.start, stretch.end)
            assert found == {stretch.speaker}, (
                f"T3: from {stretch.start} to {stretch.end} the speaker {stretch.speaker} holds "
                f"the floor, and the turn is that of {found}"
            )


def in_one_go(run: list[VoiceTurn]) -> tuple[int, int]:
    # How long voices that follow one another hold the floor in one go, in ticks: without the
    # silences between them, and with them.
    return held_for(run).total(), round((run[-1].end - run[0].start) * TICKS)


def alone_for(ticks: int) -> Cast:
    # Two speakers, and between them one voice that holds the floor for so many ticks.
    long = 10 * THIRTY_SECONDS
    floor = taken_in_turn(long, ticks, long)
    return Cast(floor=floor, speakers=[floor[0].speaker, floor[2].speaker], runs=[[floor[1]]])


@given(cast=casts())
@example(cast=alone_for(TWO_SECONDS))
def test_where_voices_of_no_speaker_hold_the_floor_for_two_seconds_the_turn_is_nobodys(
    cast: Cast,
) -> None:
    turns = speaker_turns(cast.floor)
    for run in cast.runs:
        held, _ = in_one_go(run)
        if held >= TWO_SECONDS:
            found = {holder for turn in run for holder in holders(turns, turn.start, turn.end)}
            assert found == {None}, (
                f"T3: from {run[0].start} to {run[-1].end} voices that are no speakers' hold the "
                f"floor for 2 seconds or more in one go, and the turn is that of {found}"
            )


@given(cast=casts())
@example(cast=alone_for(TWO_SECONDS - 1))
def test_where_voices_of_no_speaker_hold_the_floor_for_less_no_turn_of_theirs_is_left(
    cast: Cast,
) -> None:
    turns = speaker_turns(cast.floor)
    for run in cast.runs:
        _, long = in_one_go(run)
        if long < TWO_SECONDS:
            found = {holder for turn in run for holder in holders(turns, turn.start, turn.end)}
            assert found <= {UNHELD, *cast.speakers}, (
                f"T3: from {run[0].start} to {run[-1].end} voices that are no speakers' hold the "
                f"floor for less than 2 seconds, and a turn of theirs is left, that of {found}"
            )


@given(report=st.one_of(reports(), successions(), casts().map(lambda cast: cast.floor)))
def test_neighbouring_turns_never_have_the_same_speaker(report: list[VoiceTurn]) -> None:
    turns = speaker_turns(report)
    alike = [(one, after) for one, after in pairwise(turns) if one.speaker == after.speaker]
    assert not alike, f"T3: neighbouring turns have the same speaker: {alike}"


@given(report=st.one_of(reports(), successions(), casts().map(lambda cast: cast.floor)))
def test_speaker_turns_are_in_order_and_do_not_overlap(report: list[VoiceTurn]) -> None:
    turns: list[SpeakerTurn] = speaker_turns(report)
    unordered = [turn for turn in turns if turn.end <= turn.start] + [
        turn for one, turn in pairwise(turns) if turn.start < one.end
    ]
    assert not unordered, f"T3: speaker turns are out of order or overlap: {unordered}"
