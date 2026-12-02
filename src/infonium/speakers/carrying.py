import re
from collections import Counter

from infonium.document import WORD_GAP, Document, SpeakerId, is_unspaced
from infonium.speakers.spoken import utterances_of

# So many words in a row tell a place in a recording, where they stand in this row once. Two
# readings of one recording have most such rows in common, though one was recognised or cut
# otherwise, or its sound begins with another advertisement; two recordings have hardly any.
ROW = 4
WORD = re.compile(r"\w+")


def words_of(text: str) -> list[str]:
    # Each character of a script written without spaces is a word.
    parted = "".join(
        f"{WORD_GAP}{character}{WORD_GAP}" if is_unspaced(character) else character
        for character in text.casefold()
    )
    return WORD.findall(parted)


def rows_of(document: Document) -> dict[tuple[str, ...], SpeakerId]:
    # The rows of words that a recording's document holds once and that one speaker says, with
    # that speaker.
    said = [
        (word, utterance.speaker)
        for utterance in utterances_of(document)
        for word in words_of(utterance.text)
    ]
    stretches = [said[start : start + ROW] for start in range(len(said) - ROW + 1)]
    rows = [(tuple(word for word, _ in row), {speaker for _, speaker in row}) for row in stretches]
    times = Counter(row for row, _ in rows)
    return {
        row: speaker
        for row, speakers in rows
        if times[row] == 1 and len(speakers) == 1
        for speaker in speakers
        if speaker is not None
    }


def same_speakers(earlier: Document, later: Document) -> dict[SpeakerId, SpeakerId]:
    # The speakers of a document of a recording, each with the speaker of another document of it
    # who is the same: each says more of the same rows of words as the other than as anyone else.
    # The later speaker says more than half of the rows that the earlier one says, so no other
    # speaker of the later document says as many of them; and no other speaker of the earlier
    # document says as many rows that the later one says too.
    if earlier.id == later.id:
        return {speaker: speaker for speaker in later.speakers}
    before, after = rows_of(earlier), rows_of(later)
    common = Counter((before[row], after[row]) for row in before.keys() & after.keys())
    said = Counter(before.values())
    return {
        one: other
        for (one, other), count in common.items()
        if count > said[one] / 2
        and all(
            count > others
            for (anyone, someone), others in common.items()
            if someone == other and anyone != one
        )
    }
