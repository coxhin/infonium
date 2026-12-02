import re
from bisect import bisect_right
from collections import defaultdict
from itertools import islice, zip_longest
from unicodedata import category, normalize

from infonium.document import SpeakerId, is_unspaced
from infonium.speakers.turns import MOMENT_SECONDS, SpeakerTurn
from infonium.transcript import PUNCTUATION, Transcript, Utterance

# The times of an utterance and of the turns are measured apart, by the captions or the
# recogniser and by the engine, and neither is exact. A turn at the edge of an utterance that
# covers less of it than this is its neighbour's, and one that covers less than a frame covers
# none of it.
EDGE_SECONDS = 0.35
FRAME_SECONDS = 0.01
# Where an utterance that speakers share is cut between them: after a mark that ends a sentence,
# else after one that ends a clause, else at a space, and in a script written without spaces
# between two of its characters. A mark of Latin script ends nothing inside a word or a number,
# as in 3.7 and 10:30: a space follows it, or the marks that close a quotation and a space. Of
# the places of one kind the one is taken that lies nearest to where the change of speakers
# falls, by how much of the utterance's time has passed; one that lies further from there than
# this part of the utterance, and than so many characters, is left to the next kind.
SENTENCE_ENDS = re.compile(
    r"[.?!\N{HORIZONTAL ELLIPSIS}]+"
    r"[\"'\N{RIGHT DOUBLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK})\]]*\s+"
    r"|[\N{IDEOGRAPHIC FULL STOP}\N{FULLWIDTH QUESTION MARK}\N{FULLWIDTH EXCLAMATION MARK}]+"
    r"[\N{RIGHT DOUBLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK}"
    r"\N{RIGHT CORNER BRACKET}\N{RIGHT WHITE CORNER BRACKET}"
    r"\N{FULLWIDTH RIGHT PARENTHESIS}]*\s*"
)
CLAUSE_ENDS = re.compile(
    r"[,;:]+\s+|\N{EM DASH}+\s*"
    r"|[\N{FULLWIDTH COMMA}\N{FULLWIDTH SEMICOLON}\N{FULLWIDTH COLON}\N{IDEOGRAPHIC COMMA}]+\s*"
)
SPACES = re.compile(r"\s+")
# The general categories of the marks that open what follows them, as a bracket or a quotation.
OPENING_MARKS = {"Ps", "Pi"}
SENTENCE_REACH = 0.30
CLAUSE_REACH = 0.12
WORD_REACH = 0.08
LEAST_REACH_CHARACTERS = 12


def cut_places(text: str) -> list[tuple[list[int], float]]:
    # The places at which a text may be cut, by their kinds, the best first, each kind with how
    # far from the change of speakers its places are taken.
    between = [
        place
        for place in range(1, len(text))
        if is_unspaced(text[place - 1])
        and is_unspaced(text[place])
        and not category(text[place]).startswith(PUNCTUATION)
        and category(text[place - 1]) not in OPENING_MARKS
        and not (is_full_width(text[place - 1]) and is_full_width(text[place]))
    ]
    marked = [
        ([mark.end() for mark in marks.finditer(text) if mark.end() < len(text)], reach)
        for marks, reach in (
            (SENTENCE_ENDS, SENTENCE_REACH),
            (CLAUSE_ENDS, CLAUSE_REACH),
            (SPACES, WORD_REACH),
        )
    ]
    return [*marked, (between, WORD_REACH)]


def is_full_width(character: str) -> bool:
    # Whether a character is a letter or a digit of Latin script as wide as a Chinese one, which
    # makes words and numbers with those beside it.
    return character.isalnum() and normalize("NFKC", character).isascii()


def has_letters(text: str) -> bool:
    return any(character.isalnum() for character in text)


def cut_near(text: str, after: int, target: float) -> list[int]:
    # The place to cut a text at, after a place it is cut at already, nearest to where it should
    # be, and none where the text has no such place: each side of a cut holds letters.
    for places, reach in cut_places(text):
        furthest = max(reach * len(text), LEAST_REACH_CHARACTERS)
        near = [
            place
            for place in places
            if place > after
            and abs(place - target) <= furthest
            and has_letters(text[after:place])
            and has_letters(text[place:])
        ]
        if near:
            return [min(near, key=lambda place: abs(place - target))]
    return []


def given_whole(utterance: Utterance, turns: list[SpeakerTurn]) -> list[Utterance]:
    # An utterance that is the one's who speaks most of it.
    spoken: defaultdict[SpeakerId | None, float] = defaultdict(float)
    for turn in turns:
        spoken[turn.speaker] += turn.end - turn.start
    most = max(spoken, key=lambda speaker: spoken[speaker])
    return [utterance.model_copy(update={"speaker": most})]


def divided(utterance: Utterance, turns: list[SpeakerTurn]) -> list[Utterance]:
    # An utterance cut between the speakers whose turns cover it, each piece from the moment its
    # speaker takes the floor; whole where one speaks it, or where it cannot be cut, and then
    # the one's who speaks most of it.
    while len(turns) > 1 and turns[0].end - turns[0].start < EDGE_SECONDS:
        turns = turns[1:]
    while len(turns) > 1 and turns[-1].end - turns[-1].start < EDGE_SECONDS:
        turns = turns[:-1]
    text = utterance.text
    spoken = sum(turn.end - turn.start for turn in turns)
    cuts = [0]
    passed = 0.0
    for turn in turns[:-1]:
        passed += turn.end - turn.start
        cut = cut_near(text, cuts[-1], len(text) * passed / spoken)
        if not cut:
            return given_whole(utterance, turns)
        cuts += cut
    moments = [utterance.moment, *(turn.start for turn in turns[1:])]
    ends = [*moments[1:], utterance.moment + utterance.duration]
    return [
        Utterance(
            text=text[start:end],
            moment=moment,
            duration=max(0.0, over - moment),
            speaker=turn.speaker,
        )
        for start, end, moment, over, turn in zip(
            cuts, [*cuts[1:], len(text)], moments, ends, turns, strict=True
        )
    ]


def covering(utterance: Utterance, turns: list[SpeakerTurn], first: int) -> list[SpeakerTurn]:
    # The parts of the turns that cover an utterance, from the one given on.
    over = utterance.moment + utterance.duration
    parts: list[SpeakerTurn] = []
    for turn in islice(turns, first, None):
        if turn.start >= over:
            break
        start, end = max(turn.start, utterance.moment), min(turn.end, over)
        if end - start >= FRAME_SECONDS:
            parts.append(SpeakerTurn(speaker=turn.speaker, start=start, end=end))
    return parts


def distance(utterance: Utterance, turn: SpeakerTurn) -> float:
    # How far an utterance that a turn does not cover lies from it.
    over = utterance.moment + utterance.duration
    return max(turn.start - over, utterance.moment - turn.end, 0.0)


def with_speakers(transcript: Transcript, turns: list[SpeakerTurn]) -> Transcript:
    # A transcript whose utterances are given to the speakers whose turns they are spoken in,
    # with every word of it in the order it was in. An utterance that no turn covers is the one's
    # whose turn is beside it, and one that lies apart from every turn is nobody's.
    starts = [turn.start for turn in turns]
    spoken: list[Utterance] = []
    for utterance, later in zip_longest(transcript.utterances, transcript.utterances[1:]):
        first = max(0, bisect_right(starts, utterance.moment) - 1)
        parts = covering(utterance, turns, first)
        beside = [
            turn for turn in turns[first : first + 2] if distance(utterance, turn) <= MOMENT_SECONDS
        ]
        if parts:
            pieces = divided(utterance, parts)
            # Captions that overlap keep the order of their words: one is not cut where its last
            # piece would begin after the next caption.
            if later is not None and pieces[-1].moment > later.moment:
                pieces = given_whole(utterance, parts)
        elif beside:
            nearest = min(beside, key=lambda turn: distance(utterance, turn))
            pieces = [utterance.model_copy(update={"speaker": nearest.speaker})]
        else:
            pieces = [utterance]
        spoken += pieces
    return Transcript(utterances=spoken)
