from collections import defaultdict
from itertools import groupby
from typing import Annotated, Self

from pydantic import BaseModel, Field, model_validator

from infonium.document import Seconds, SpeakerId

# A stretch of another voice between two stretches of one voice, shorter than this, does not
# take the floor from that one: it is a word of agreement, or a flicker of the engine's.
INTERJECTION_SECONDS = 0.5
# A voice is a speaker's where it holds the floor this long in all, or, as a short recording's
# speakers do, for this part of what is spoken. Any other is that of an announcer, a sponsor, a
# clip that is played, a question from the hall, or a flicker of the engine's. Where such voices
# hold the floor for a moment only, the moment goes to what is said around it; where they hold
# it longer, no speaker does. In 16 radio programmes of 70,510 words, as many voices as the
# engine tells apart left 9.8% of the words with another person than the one who says them, 10.4%
# with the words of voices that are no speakers' given to the speaker beside them, and 9.5% with
# those words given to nobody.
SPEAKER_SECONDS = 30.0
SPEAKER_SHARE = 0.1
MOMENT_SECONDS = 2.0
# One voice speaking alone needs no telling apart.
FEWEST_SPEAKERS = 2
# No recording is as long as this, and no moment of one is as late.
YEAR_SECONDS = 366 * 86400.0
Moment = Annotated[Seconds, Field(le=YEAR_SECONDS)]


class VoiceTurn(BaseModel):
    # A stretch of a recording in which one voice speaks. Voices may speak at once.
    speaker: SpeakerId
    start: Moment
    end: Moment

    @model_validator(mode="after")
    def ends_after_it_starts(self) -> Self:
        if self.end <= self.start:
            raise ValueError("a turn ends after it starts")
        return self


class SpeakerTurn(BaseModel):
    # A stretch of a recording in which one of its speakers holds the floor, or none of them.
    speaker: SpeakerId | None
    start: Seconds
    end: Seconds


def floor_turns(turns: list[VoiceTurn]) -> list[VoiceTurn]:
    # Who holds the floor, one voice at a time, in the order they speak. Where several voices
    # speak at once, the one that holds the floor keeps it, and where it is silent the one whose
    # turn is the longest takes it. A voice keeps the floor through a silence that no other
    # voice ends, and through an interjection.
    events = sorted(
        (moment, opens, number)
        for number, turn in enumerate(turns)
        for moment, opens in ((turn.start, True), (turn.end, False))
    )
    speaking: dict[int, VoiceTurn] = {}
    floor: list[VoiceTurn] = []
    since = 0.0
    for moment, at_once in groupby(events, key=lambda event: event[0]):
        if speaking:
            holder = floor[-1].speaker if floor else None
            holding = [turn for turn in speaking.values() if turn.speaker == holder]
            taking = max(
                holding or speaking.values(), key=lambda turn: (turn.end - turn.start, turn.speaker)
            )
            if taking.speaker == holder:
                floor[-1] = floor[-1].model_copy(update={"end": moment})
            else:
                floor.append(VoiceTurn(speaker=taking.speaker, start=since, end=moment))
            while has_interjection(floor):
                floor[-3:] = [floor[-3].model_copy(update={"end": floor[-1].end})]
        for _, opens, number in at_once:
            if opens:
                speaking[number] = turns[number]
            else:
                del speaking[number]
        since = moment
    return floor


def has_interjection(floor: list[VoiceTurn]) -> bool:
    # Whether the last voice but one took the floor for an interjection of the voice before it,
    # which has it again.
    match floor:
        case [*_, before, between, after]:
            return (
                before.speaker == after.speaker
                and between.end - between.start < INTERJECTION_SECONDS
            )
        case _:
            return False


def speaker_turns(turns: list[VoiceTurn]) -> list[SpeakerTurn]:
    # The turns of a recording's speakers, and between them those that no speaker holds the
    # floor for. A recording of fewer than two speakers has none: who speaks is not told apart.
    floor = floor_turns(turns)
    held: defaultdict[SpeakerId, float] = defaultdict(float)
    for turn in floor:
        held[turn.speaker] += turn.end - turn.start
    least = min(SPEAKER_SECONDS, SPEAKER_SHARE * sum(held.values()))
    speakers = {speaker for speaker, seconds in held.items() if seconds >= least}
    if len(speakers) < FEWEST_SPEAKERS:
        return []
    speaking: list[SpeakerTurn] = []
    for is_speakers, run in groupby(floor, key=lambda turn: turn.speaker in speakers):
        following = list(run)
        if is_speakers:
            speaking += [
                SpeakerTurn(speaker=turn.speaker, start=turn.start, end=turn.end)
                for turn in following
            ]
        elif following[-1].end - following[0].start >= MOMENT_SECONDS:
            speaking.append(
                SpeakerTurn(speaker=None, start=following[0].start, end=following[-1].end)
            )
    return [
        SpeakerTurn(speaker=speaker, start=stretch[0].start, end=stretch[-1].end)
        for speaker, run_of_one in groupby(speaking, key=lambda turn: turn.speaker)
        for stretch in [list(run_of_one)]
    ]
