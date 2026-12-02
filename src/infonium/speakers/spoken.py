from itertools import groupby

from pydantic import BaseModel

from infonium.document import WORD_GAP, Document, Paragraph, SpeakerId, TimePlace
from infonium.transcript import Utterance


class Said(BaseModel):
    # What one voice says before another does, or a part of it.
    speaker: SpeakerId | None
    said: str


def utterances_of(document: Document) -> list[Utterance]:
    # What is said in a recording as its document keeps it: for each place of a block, the words
    # said there.
    return [
        Utterance(
            text=block.text[place.start : place.end],
            moment=place.moment,
            duration=place.duration,
            speaker=block.speaker,
        )
        for block in document.blocks
        if isinstance(block, Paragraph)
        for place in block.places
        if isinstance(place, TimePlace)
    ]


def turns_of(utterances: list[Utterance]) -> list[Said]:
    return [
        Said(speaker=speaker, said=WORD_GAP.join(utterance.text for utterance in run))
        for speaker, run in groupby(utterances, key=lambda utterance: utterance.speaker)
    ]
