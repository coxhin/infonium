from collections import defaultdict

from infonium.document import Document, SpeakerId
from infonium.speakers.spoken import utterances_of
from infonium.transcript import Utterance


def common_seconds(
    earlier: list[Utterance], later: list[Utterance]
) -> dict[tuple[SpeakerId, SpeakerId], float]:
    # For how long a speaker of one transcript of a recording and a speaker of another speak at
    # the same time. Both transcripts are in the order they are spoken.
    common: defaultdict[tuple[SpeakerId, SpeakerId], float] = defaultdict(float)
    first = 0
    for utterance in later:
        while first < len(earlier) and is_over(earlier[first], utterance.moment):
            first += 1
        over = utterance.moment + utterance.duration
        for before in earlier[first:]:
            if before.moment >= over:
                break
            start = max(before.moment, utterance.moment)
            end = min(before.moment + before.duration, over)
            if before.speaker is not None and utterance.speaker is not None:
                common[before.speaker, utterance.speaker] += max(0.0, end - start)
    return common


def is_over(utterance: Utterance, moment: float) -> bool:
    return utterance.moment + utterance.duration <= moment


def same_speakers(earlier: Document, later: Document) -> dict[SpeakerId, SpeakerId]:
    # The speakers of a document of a recording, each with the speaker of another document of it
    # who is the same: each speaks at the same time as the other for longer than as anyone else,
    # and for more than half of the time the earlier one speaks.
    if earlier.id == later.id:
        return {speaker: speaker for speaker in later.speakers}
    said = utterances_of(earlier)
    spoken: defaultdict[SpeakerId, float] = defaultdict(float)
    for utterance in said:
        if utterance.speaker is not None:
            spoken[utterance.speaker] += utterance.duration
    common = common_seconds(said, utterances_of(later))
    return {
        before: after
        for (before, after), seconds in common.items()
        if seconds > spoken[before] / 2
        and all(
            seconds > other
            for pair, other in common.items()
            if (pair[0] == before) != (pair[1] == after)
        )
    }
