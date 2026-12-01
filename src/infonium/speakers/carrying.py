from collections import defaultdict

from infonium.document import Document, Naming, Speaker, SpeakerId
from infonium.speakers.names import utterances_of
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
    # in an earlier document of it who are the same: the one of either document who speaks at the
    # same time as the other for longest, and for more than half of the time the earlier speaks.
    said = utterances_of(earlier)
    spoken: defaultdict[SpeakerId, float] = defaultdict(float)
    for utterance in said:
        if utterance.speaker is not None:
            spoken[utterance.speaker] += utterance.duration
    carried = dict(later.speakers)
    named: set[SpeakerId] = set()
    common = common_seconds(said, utterances_of(later))
    longest_first = sorted(common.items(), key=lambda shared: (-shared[1], shared[0]))
    for (before, after), seconds in longest_first:
        speaker = earlier.speakers[before]
        if (
            speaker.naming is Naming.GIVEN
            and before not in named
            and after in later.speakers
            and carried[after] == later.speakers[after]
            and seconds > spoken[before] / 2
        ):
            named.add(before)
            carried[after] = speaker
    return carried
