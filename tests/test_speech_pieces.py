from array import array
from functools import cache
from itertools import accumulate, pairwise
from random import Random

from hypothesis import example, given
from hypothesis import strategies as st
from pydantic import BaseModel

from infonium.speech import Piece, pieces

# The judgments of P1 to P4: how the sound of a recording is cut into the pieces a recogniser
# hears. Sound is 16,000 samples a second, each a whole number of two bytes.
SAMPLE_BYTES = 2
SECOND = 16_000
SLIVER = SECOND // 10
LONGEST_PIECE = 16 * SECOND
LONGEST_PIECE_SLIVERS = LONGEST_PIECE // SLIVER
# A time is told in seconds by a float, which a sample's moment is found from by rounding.
SAMPLE_TOLERANCE = 0.01 / SECOND


class Sound(BaseModel):
    # A sound of so many samples, how loud each sliver of it is, and the samples before which its
    # speakers change, as far as they change in it.
    samples: int
    loudness: list[int]
    changes: list[int] = []

    def slivers(self) -> list[bytes]:
        # The sound as the decoder gives it, a tenth of a second at a time, the last shorter where
        # the sound ends in it.
        return [
            sliver(loudness, min(SLIVER, self.samples - number * SLIVER))
            for number, loudness in enumerate(self.loudness)
        ]

    def moments(self) -> list[float]:
        return [change / SECOND for change in self.changes]


@cache
def sliver(loudness: int, samples: int) -> bytes:
    # A sliver as loud as it is told to be, however its loudness is measured.
    return array("h", [loudness, -loudness] * SLIVER)[:samples].tobytes()


# How far a change of speakers is from the change before it, in samples: not at all or hardly,
# about a second, within a piece, about as long as a piece may be, less than a second further than
# that, or further.
steps = st.one_of(
    st.integers(0, SECOND),
    st.integers(SECOND - 2, SECOND + 2),
    st.integers(SECOND, LONGEST_PIECE),
    st.integers(LONGEST_PIECE - 2, LONGEST_PIECE + 2),
    st.integers(LONGEST_PIECE, LONGEST_PIECE + SECOND),
    st.integers(LONGEST_PIECE, 3 * LONGEST_PIECE),
)
lengths = st.one_of(
    st.integers(0, 2 * SECOND),
    st.integers(LONGEST_PIECE - 2, LONGEST_PIECE + 2),
    st.integers(LONGEST_PIECE, LONGEST_PIECE + SECOND + 2),
    st.integers(LONGEST_PIECE, 5 * LONGEST_PIECE),
    st.integers(0, 600).map(lambda slivers: slivers * SLIVER),
)


@st.composite
def sounds(draw: st.DrawFn) -> Sound:
    # Sounds of up to two minutes, of any length or that end as long after one of their changes of
    # speakers as a change may lie after another; with up to eight changes, and one more within
    # about a second of the end at times, some past the end. A sound is loud but in one sliver
    # before most of its changes and before its end, within a second and a half.
    changes = list(accumulate(draw(st.lists(steps, max_size=8))))
    samples = draw(lengths)
    ends_after_a_change = draw(st.booleans())
    if changes and ends_after_a_change:
        samples = min(draw(st.sampled_from(changes)), 4 * LONGEST_PIECE) + draw(steps)
    changes += [max(samples - draw(st.integers(0, SECOND + 2)), 0)] * draw(st.integers(0, 1))
    changes = sorted(change for change in changes if change <= samples + 2 * SECOND)
    count = -(-samples // SLIVER)
    chance = Random(draw(st.integers(0, 2**32)))
    loudness = [chance.randrange(2_000, 30_000) for _ in range(count)]
    for edge in [*changes, samples]:
        quiet = edge // SLIVER - draw(st.one_of(st.just(count + 1), *[st.integers(0, 15)] * 3))
        if 0 <= quiet < count:
            loudness[quiet] = chance.randrange(0, 1_000)
    return Sound(samples=samples, loudness=loudness, changes=changes)


@st.composite
def sounds_that_end_shortly_after_a_piece(draw: st.DrawFn) -> Sound:
    # Sounds that end 16 to 17 seconds after their start, or after a change of speakers, and at
    # times with a change in their last second. A sound is as loud all along but in one sliver of
    # the 16th of those seconds.
    change = draw(st.one_of(st.just(0), st.integers(SECOND, LONGEST_PIECE)))
    samples = change + LONGEST_PIECE + draw(st.integers(1, SECOND - 1))
    loudness = [20_000] * -(-samples // SLIVER)
    loudness[(change + LONGEST_PIECE) // SLIVER - draw(st.integers(1, 9))] = 1_000
    late = draw(st.lists(st.integers(samples - SECOND + 1, samples - 1), max_size=1))
    return Sound(samples=samples, loudness=loudness, changes=[*([change] if change else []), *late])


any_sound = st.one_of(sounds(), sounds_that_end_shortly_after_a_piece())


def cut(sound: Sound) -> list[Piece]:
    return list(pieces(iter(sound.slivers()), sound.moments()))


def samples_of(piece: Piece) -> int:
    return len(piece.sound) // SAMPLE_BYTES


def starts_of(cut_pieces: list[Piece]) -> list[int]:
    # The sample at which each piece begins, and at last the one after the sound.
    return list(accumulate(map(samples_of, cut_pieces), initial=0))


# P1: the pieces are the sound.


@given(sound=any_sound)
def test_the_pieces_joined_are_the_sound_sample_for_sample(sound: Sound) -> None:
    joined = b"".join(piece.sound for piece in cut(sound))
    assert joined == b"".join(sound.slivers()), (
        "P1: the pieces joined are not the sound, sample for sample"
    )


@given(sound=any_sound)
def test_a_pieces_moment_and_duration_are_where_its_samples_lie(sound: Sound) -> None:
    cut_pieces = cut(sound)
    for piece, (start, end) in zip(cut_pieces, pairwise(starts_of(cut_pieces)), strict=True):
        assert (
            abs(piece.moment - start / SECOND) < SAMPLE_TOLERANCE
            and abs(piece.duration - (end - start) / SECOND) < SAMPLE_TOLERANCE
        ), (
            f"P1: a piece of the samples {start} to {end} is said to begin at {piece.moment} s "
            f"and to last {piece.duration} s"
        )


@given(sound=any_sound)
def test_no_piece_is_longer_than_16_seconds(sound: Sound) -> None:
    long = [samples_of(piece) for piece in cut(sound) if samples_of(piece) > LONGEST_PIECE]
    assert not long, f"P1: pieces of {long} samples are longer than 16 seconds"


# P2: no piece is too short for a recogniser.


@given(sound=any_sound)
def test_no_piece_is_shorter_than_a_second_but_where_the_whole_sound_is(sound: Sound) -> None:
    lengths_found = [samples_of(piece) for piece in cut(sound)]
    short = [length for length in lengths_found if length < min(SECOND, sound.samples)]
    assert not short, (
        f"P2: a sound of {sound.samples} samples is cut into pieces of {lengths_found}, of which "
        f"{short} are shorter than a second"
    )


# P3: a piece begins where the speakers change.


@given(sound=any_sound)
def test_a_piece_begins_where_the_speakers_change(sound: Sound) -> None:
    starts = starts_of(cut(sound))
    for before, change in pairwise([0, *sound.changes]):
        if change - before >= SECOND and sound.samples - change >= SECOND:
            assert change in starts, (
                f"P3: the speakers change before the sample {change}, a second or more after the "
                f"change before and before the end, and no piece begins there but at {starts}"
            )


# P4: without changes a piece ends in a quiet place.


@st.composite
def unchanging_sounds(draw: st.DrawFn) -> Sound:
    # Sounds without a change of speakers, of up to 80 seconds, whose slivers are as loud as one
    # another at times: silent, or one of two to a thousand loudnesses.
    samples = draw(lengths)
    levels = [0, *(30_000 // n for n in range(1, draw(st.sampled_from([2, 5, 1_000]))))]
    chance = Random(draw(st.integers(0, 2**32)))
    loudness = [chance.choice(levels) for _ in range(-(-samples // SLIVER))]
    return Sound(samples=samples, loudness=loudness)


any_unchanging_sound = st.one_of(
    unchanging_sounds(),
    sounds_that_end_shortly_after_a_piece().map(
        lambda sound: sound.model_copy(update={"changes": []})
    ),
)


def looked_at(left: int) -> int:
    # How many slivers of so many samples that are left a piece is ended in: those of 16 seconds,
    # and of fewer than 17 seconds all but the last second.
    return min(left - SECOND, LONGEST_PIECE) // SLIVER


@given(sound=any_unchanging_sound)
@example(sound=Sound(samples=LONGEST_PIECE + SECOND, loudness=[1_000] * 170))
def test_without_changes_a_piece_ends_before_the_quietest_sliver_of_the_later_half_it_may_hold(
    sound: Sound,
) -> None:
    for start, end in pairwise(starts_of(cut(sound))[:-1]):
        assert start % SLIVER == end % SLIVER == 0, (
            f"P4: a piece of the samples {start} to {end} does not end where a sliver does"
        )
        count = looked_at(sound.samples - start)
        held = sound.loudness[start // SLIVER :][:count]
        ended_before = (end - start) // SLIVER
        # Of an odd number of slivers the one in the middle is of the later half or not.
        assert count // 2 <= ended_before < count, (
            f"P4: a piece ends after {ended_before} of {count} slivers, not in their later half"
        )
        quietest = {min(held[count // 2 :]), min(held[(count + 1) // 2 :])}
        assert held[ended_before] in quietest, (
            f"P4: a piece ends before a sliver as loud as {held[ended_before]}, where the quietest "
            f"of the later half of the {count} it may end in is as loud as {min(quietest)}"
        )


@given(sound=any_unchanging_sound)
@example(sound=Sound(samples=LONGEST_PIECE, loudness=[1_000] * LONGEST_PIECE_SLIVERS))
@example(sound=Sound(samples=LONGEST_PIECE + 1, loudness=[1_000] * (LONGEST_PIECE_SLIVERS + 1)))
def test_without_changes_what_is_left_of_16_seconds_or_less_is_the_last_piece(
    sound: Sound,
) -> None:
    starts = starts_of(cut(sound))[:-1]
    uncut = [start for start in starts if sound.samples - start <= LONGEST_PIECE]
    assert uncut == starts[-1:], (
        f"P4: of a sound of {sound.samples} samples, pieces begin at {starts}: the last, and it "
        "alone, is to begin with 16 seconds left or less"
    )
