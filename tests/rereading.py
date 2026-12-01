from enum import StrEnum

from hypothesis import strategies as st

from tests.recordings import ENGINE_IDS, QUARTER, Caption, Talk, captions_of

# The recordings a test makes up, as they are read again: changed as a recording that is published
# anew, recognised anew or heard anew by the speaker engine is.

# How far the engine hears an edge of a turn from where it heard it before, and how much later a
# recording begins at most where other advertisements stand before it, in quarters of a second; and
# how many words of a turn are heard otherwise at most as a recording is read again, and what is
# heard in their place.
MOST_MOVED = 8
MOST_LATER = 480
MOST_HEARD_OTHERWISE = 3
AGAIN = "again"


@st.composite
def recaptioned(draw: st.DrawFn, talk: Talk, heard: str = AGAIN) -> Talk:
    # The same recording with other captions: what is said in each turn is cut otherwise, and up to
    # three words of it are heard otherwise, one word of the recording at least.
    captions: list[Caption] = []
    changed = draw(st.integers(0, len(talk.turns) - 1))
    for number, turn in enumerate(talk.turns):
        in_turn = [said.text for said in talk.captions if turn.start <= said.moment < turn.end]
        words = " ".join(in_turn).split()
        otherwise = draw(
            st.sets(
                st.integers(0, len(words) - 1),
                min_size=1 if number == changed else 0,
                max_size=MOST_HEARD_OTHERWISE,
            )
        )
        said = [heard if place in otherwise else word for place, word in enumerate(words)]
        captions += draw(captions_of(turn, said))
    return talk.model_copy(update={"captions": captions})


@st.composite
def shared_otherwise(draw: st.DrawFn, talk: Talk, most: int) -> Talk:
    # The same recording as the engine hears other voices in it, two at least and so many at most,
    # each of which speaks any of its turns.
    heard = draw(
        st.lists(
            st.integers(0, most - 1), min_size=len(talk.turns), max_size=len(talk.turns)
        ).filter(lambda voices: len(set(voices)) > 1)
    )
    voices = [list(dict.fromkeys(heard)).index(voice) for voice in heard]
    turns = [
        turn.model_copy(update={"voice": voice})
        for turn, voice in zip(talk.turns, voices, strict=True)
    ]
    captions = [
        said.model_copy(update={"voice": turn.voice})
        for turn in turns
        for said in talk.captions
        if turn.start <= said.moment < turn.end
    ]
    ids = draw(st.permutations(ENGINE_IDS))[: len(set(voices))]
    return Talk(turns=turns, captions=captions, ids=ids)


class Change(StrEnum):
    CAPTIONS = "changed captions"
    EDGES = "other edges of its turns"
    NUMBERS = "the engine's numbers for its voices exchanged"
    LATER = "other advertisements before it"


@st.composite
def read_anew(draw: st.DrawFn, talk: Talk, always: frozenset[Change] = frozenset()) -> Talk:
    # A recording as it is read anew, with one or more of the changes, those always made among
    # them: other captions, each edge of a turn up to two seconds from where it was, the ids of its
    # voices, or any of the engine's, given to them in another order, and all of it up to two
    # minutes later.
    changes = draw(st.sets(st.sampled_from(Change), min_size=1)) | always
    anew = draw(recaptioned(talk)) if Change.CAPTIONS in changes else talk
    if Change.EDGES in changes:
        moved = st.integers(-MOST_MOVED, MOST_MOVED).map(lambda quarters: quarters * QUARTER)
        turns = [
            turn.model_copy(
                update={"start": max(0.0, turn.start + draw(moved)), "end": turn.end + draw(moved)}
            )
            for turn in anew.turns
        ]
        anew = anew.model_copy(update={"turns": turns})
    if Change.NUMBERS in changes:
        ids = draw(st.permutations(talk.ids) | st.permutations(ENGINE_IDS))
        anew = anew.heard_as(ids[: len(talk.ids)])
    if Change.LATER in changes:
        anew = anew.later(draw(st.integers(1, MOST_LATER)) * QUARTER)
    return anew
