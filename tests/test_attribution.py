from collections.abc import Sequence
from itertools import pairwise

from hypothesis import assume, given
from hypothesis import strategies as st

from infonium.document import Paragraph, TimePlace
from infonium.speakers.attribution import with_speakers
from infonium.speakers.turns import SpeakerTurn
from infonium.transcript import Transcript, Utterance, transcript_blocks
from tests.voices import (
    TICKS,
    TWO_SECONDS,
    VOICES,
    Written,
    cuts,
    speaker_turn,
    speaker_turns,
    texts,
    transcripts,
    utterance,
)

# The judgments of A1, A2 and A5: whose the words of a transcript are, by the turns of its speakers.
TIME_TOLERANCE = 1e-6


# A1: every word stays.


@given(spoken=transcripts(), turns=speaker_turns())
def test_every_word_of_a_transcript_stays_in_its_order(
    spoken: tuple[Transcript, list[Written]], turns: list[SpeakerTurn]
) -> None:
    assert all(cut.pieces for cut in cuts(spoken[0], turns)), "A1: an utterance became no piece"


@given(spoken=transcripts(), turns=speaker_turns())
def test_the_pieces_are_in_the_order_they_are_spoken(
    spoken: tuple[Transcript, list[Written]], turns: list[SpeakerTurn]
) -> None:
    pieces = with_speakers(spoken[0], turns).utterances
    unordered = [(one, after) for one, after in pairwise(pieces) if after.moment < one.moment]
    assert not unordered, f"A1: pieces are not in the order they are spoken: {unordered}"


@given(spoken=transcripts(), turns=speaker_turns())
def test_a_piece_lies_within_the_time_of_the_utterance_it_comes_from(
    spoken: tuple[Transcript, list[Written]], turns: list[SpeakerTurn]
) -> None:
    for cut in cuts(spoken[0], turns):
        begins = cut.whole.moment - TIME_TOLERANCE
        ends = cut.whole.moment + cut.whole.duration + TIME_TOLERANCE
        for piece in cut.pieces:
            assert begins <= piece.moment and piece.moment + piece.duration <= ends, (
                f"A1: {piece} lies outside of the time of the utterance it comes from, from "
                f"{cut.whole.moment} s for {cut.whole.duration} s"
            )


# A2: utterances that nobody shares.


@given(turns=speaker_turns())
def test_a_transcript_without_utterances_is_as_it_was(turns: list[SpeakerTurn]) -> None:
    silent = Transcript(utterances=[])
    assert with_speakers(silent, turns) == silent, (
        "A2: a transcript in which nothing is said is not as it was"
    )


@given(spoken=transcripts())
def test_without_turns_a_transcript_is_as_it_was(
    spoken: tuple[Transcript, list[Written]],
) -> None:
    transcript, _ = spoken
    assert with_speakers(transcript, []) == transcript, (
        "A2: without turns a transcript is not as it was"
    )


def span(turn: SpeakerTurn) -> tuple[int, int]:
    return round(turn.start * TICKS), round(turn.end * TICKS)


@st.composite
def spoken_within(draw: st.DrawFn, spans: Sequence[tuple[int, int]]) -> Transcript:
    # One to six utterances, each of which lies within one of the spans given, for a tick of it to
    # all of it.
    utterances: list[Utterance] = []
    for said in draw(st.lists(texts(), min_size=1, max_size=6)):
        first, last = draw(st.sampled_from(spans))
        begins = draw(st.integers(first, last - 1))
        utterances.append(utterance(said.text, begins, draw(st.integers(begins + 1, last))))
    return Transcript(utterances=sorted(utterances, key=lambda spoken: spoken.moment))


@given(data=st.data(), turns=speaker_turns())
def test_an_utterance_within_one_turn_is_that_turns_speakers_uncut(
    data: st.DataObject, turns: list[SpeakerTurn]
) -> None:
    theirs = [turn for turn in turns if turn.speaker]
    assume(theirs)
    transcript = data.draw(spoken_within([span(turn) for turn in theirs]))
    expected = [
        spoken.model_copy(update={"speaker": turn.speaker})
        for spoken in transcript.utterances
        for turn in theirs
        if turn.start <= spoken.moment and spoken.moment + spoken.duration <= turn.end
    ]
    found = with_speakers(transcript, turns).utterances
    assert found == expected, (
        "A2: utterances each of which lies within one speaker's turn are not each that speaker's, "
        f"uncut: {found}"
    )


@given(data=st.data(), turns=speaker_turns())
def test_an_utterance_within_a_turn_that_is_nobodys_has_no_speaker(
    data: st.DataObject, turns: list[SpeakerTurn]
) -> None:
    nobodys = [span(turn) for turn in turns if turn.speaker is None]
    assume(nobodys)
    transcript = data.draw(spoken_within(nobodys))
    given_to = {piece.speaker for cut in cuts(transcript, turns) for piece in cut.pieces}
    assert given_to == {None}, (
        f"A2: utterances within a turn that is nobody's are given a speaker: {given_to}"
    )


@given(data=st.data(), turns=speaker_turns(st.integers(2 * TWO_SECONDS + 3, 10 * TWO_SECONDS)))
def test_an_utterance_further_than_2_seconds_from_every_turn_has_no_speaker(
    data: st.DataObject, turns: list[SpeakerTurn]
) -> None:
    ends = [0, *(span(turn)[1] + TWO_SECONDS + 1 for turn in turns)]
    starts = [*(span(turn)[0] - TWO_SECONDS - 1 for turn in turns), ends[-1] + 10 * TICKS]
    transcript = data.draw(spoken_within(list(zip(ends, starts, strict=True))))
    given_to = {piece.speaker for cut in cuts(transcript, turns) for piece in cut.pieces}
    assert given_to == {None}, (
        f"A2: utterances further than 2 seconds from every turn are given a speaker: {given_to}"
    )


@given(
    data=st.data(),
    turns=speaker_turns(st.integers(4 * TWO_SECONDS, 10 * TWO_SECONDS)),
    beside=st.integers(0, TWO_SECONDS),
    long=st.integers(1, TWO_SECONDS),
)
def test_an_utterance_within_2_seconds_of_one_turn_alone_is_that_turns_speakers(
    data: st.DataObject, turns: list[SpeakerTurn], beside: int, long: int
) -> None:
    theirs = [turn for turn in turns if turn.speaker]
    assume(theirs)
    turn = data.draw(st.sampled_from(theirs))
    start, end = span(turn)
    begins = data.draw(st.sampled_from([start - beside - long, end + beside]))
    said = utterance(data.draw(texts()).text, begins, begins + long)
    [cut] = cuts(Transcript(utterances=[said]), turns)
    assert {piece.speaker for piece in cut.pieces} == {turn.speaker}, (
        f"A2: an utterance that lies {beside / TICKS} s from a turn of {turn.speaker}, and further "
        f"than 2 seconds from every other, is given to {[piece.speaker for piece in cut.pieces]}"
    )


@given(
    data=st.data(),
    speakers=st.permutations([*VOICES, None]),
    before=st.integers(0, TWO_SECONDS),
    after=st.integers(0, TWO_SECONDS),
    long=st.integers(1, TWO_SECONDS),
)
def test_an_utterance_within_2_seconds_of_two_turns_is_the_nearer_ones(
    data: st.DataObject, speakers: list[str | None], before: int, after: int, long: int
) -> None:
    assume(before != after)
    begins = 64 + before
    ends = begins + long
    turns = [
        speaker_turn(speakers[0], 0, 64),
        speaker_turn(speakers[1], ends + after, ends + after + 64),
    ]
    said = utterance(data.draw(texts()).text, begins, ends)
    nearer = turns[0] if before < after else turns[1]
    [cut] = cuts(Transcript(utterances=[said]), turns)
    assert {piece.speaker for piece in cut.pieces} == {nearer.speaker}, (
        f"A2: an utterance {before / TICKS} s after one turn and {after / TICKS} s before the next "
        f"is not the nearer one's, {nearer.speaker}, but given to "
        f"{[piece.speaker for piece in cut.pieces]}"
    )


# A5: a recording is the same wherever it lies in time.


@given(spoken=transcripts(), turns=speaker_turns(), later=st.integers(1, 100_000 * TICKS))
def test_moving_a_recording_in_time_moves_only_its_times(
    spoken: tuple[Transcript, list[Written]], turns: list[SpeakerTurn], later: int
) -> None:
    transcript, _ = spoken
    by = later / TICKS
    moved = Transcript(
        utterances=[
            said.model_copy(update={"moment": said.moment + by}) for said in transcript.utterances
        ]
    )
    moved_turns = [
        turn.model_copy(update={"start": turn.start + by, "end": turn.end + by}) for turn in turns
    ]
    pieces = with_speakers(transcript, turns).utterances
    moved_pieces = with_speakers(moved, moved_turns).utterances
    assert [(piece.text, piece.speaker) for piece in moved_pieces] == [
        (piece.text, piece.speaker) for piece in pieces
    ], f"A5: a recording moved by {by} s is cut otherwise, or given to others"
    strayed = [
        (piece, moved_piece)
        for piece, moved_piece in zip(pieces, moved_pieces, strict=True)
        if abs(moved_piece.moment - by - piece.moment) > TIME_TOLERANCE
        or abs(moved_piece.duration - piece.duration) > TIME_TOLERANCE
    ]
    assert not strayed, f"A5: pieces of a recording moved by {by} s are not moved by it: {strayed}"


# Beside A1 to A5: what becomes of an attributed transcript.


@given(spoken=transcripts(), turns=speaker_turns())
def test_the_blocks_of_a_transcript_give_back_its_utterances_by_their_places(
    spoken: tuple[Transcript, list[Written]], turns: list[SpeakerTurn]
) -> None:
    attributed = with_speakers(spoken[0], turns)
    given_back = [
        (block.text[place.start : place.end], place.moment, place.duration, block.speaker)
        for block in transcript_blocks(attributed)
        if isinstance(block, Paragraph)
        for place in block.places
        if isinstance(place, TimePlace)
    ]
    assert given_back == [
        (piece.text, piece.moment, piece.duration, piece.speaker) for piece in attributed.utterances
    ], (
        "the words, times and speakers at the places of a transcript's blocks are not those of its "
        f"utterances: {given_back}"
    )
