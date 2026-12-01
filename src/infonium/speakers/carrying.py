from collections import defaultdict

from infonium.document import Document, Naming, Speaker, SpeakerId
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


def carried_speakers(earlier: Document, later: Document) -> dict[SpeakerId, Speaker]:
    # The speakers of a document of a recording, those of them with the name the reader gave them
    # in an earlier document of it who are the same: each speaks at the same time as the other for
    # longer than as anyone else, and for more than half of the time the earlier one speaks.
    said = utterances_of(earlier)
    spoken: defaultdict[SpeakerId, float] = defaultdict(float)
    for utterance in said:
        if utterance.speaker is not None:
            spoken[utterance.speaker] += utterance.duration
    common = common_seconds(said, utterances_of(later))
    longest_last = sorted(common, key=lambda pair: (common[pair], pair))
    later_of = dict(longest_last)
    earlier_of = {after: before for before, after in longest_last}
    carried = dict(later.speakers)
    for before, after in later_of.items():
        speaker = earlier.speakers[before]
        if (
            speaker.naming is Naming.GIVEN
            and earlier_of[after] == before
            and common[before, after] > spoken[before] / 2
        ):
            carried[after] = speaker
    return carried
