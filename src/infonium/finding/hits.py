import re
import unicodedata
from functools import cache

from pydantic import BaseModel

from infonium.anchor import COMPARISON_FORM
from infonium.document import WORD_GAP, TextRange
from infonium.terms import (
    ANY_ENDING,
    has_word,
    is_unspaced_letter,
    is_word_character,
    phrase,
    query_parts,
    sought,
)

# Where the words of a query stand in a text, as a reader is shown them. The words are compared
# as the index compares them, decomposed, without accents and with their case folded, and parted
# as it parts them: each letter of an unspaced writing by itself, and each run of other letters,
# marks and numbers as a word.

# A word of a spaced writing that ends a part of a query is sought as the start of a word when it
# has this many letters or more, so that retriev finds retrieval; a shorter one, as a or 4, would
# be the start of most words of a library.
WORD_START_LETTERS = 2
# The most parts of a query that are sought: each is matched apart, and a document must hold
# them all.
MOST_PARTS = 12
# How much of a long sentence is shown around its first hit, and how far before the hit it
# starts, in characters.
EXCERPT_CHARACTERS = 120
EXCERPT_LEAD = 30
ELLIPSIS = "…"
# A long sentence of a spaced writing is cut at the nearest space within this many characters
# of where it would be cut, so that no word is cut in two; an unspaced writing is cut anywhere.
WORD_CUT_REACH = 15
SPACE = re.compile(r"\s")
# What ends a sentence: a full stop, question or exclamation mark of Chinese or Japanese wherever
# it stands, one of Latin script before white space, and the end of a line; with the quotation
# marks and brackets that close after it. A run of Latin marks is tried from its first mark alone,
# so that a long run that no white space follows costs its length rather than its square.
UNSPACED_ENDS = re.escape(
    "\N{IDEOGRAPHIC FULL STOP}\N{FULLWIDTH EXCLAMATION MARK}\N{FULLWIDTH QUESTION MARK}"
)
CLOSERS = re.escape(
    "\"')]"
    "\N{RIGHT DOUBLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK}"
    "\N{RIGHT CORNER BRACKET}\N{RIGHT WHITE CORNER BRACKET}"
    "\N{FULLWIDTH RIGHT PARENTHESIS}\N{RIGHT BLACK LENTICULAR BRACKET}"
    "\N{RIGHT DOUBLE ANGLE BRACKET}"
)
SENTENCE_END = re.compile(rf"[{UNSPACED_ENDS}]+[{CLOSERS}]*|(?<![.!?])[.!?]+[{CLOSERS}]*(?=\s)|\n")


class Token(BaseModel):
    # A word of a text as the index parts it, folded, and where it stands in the text, in code
    # points.
    word: str
    start: int
    end: int
    unspaced: bool


class Needle(BaseModel):
    # A part of a query as its hits are found in a text: its words in their order, and whether
    # the last is sought as the start of a word.
    tokens: list[Token]
    open_ended: bool


class SoughtPart(BaseModel):
    # A part of a query between its spaces: as the index is asked for it, and as its hits are
    # found in the texts it was found in.
    expression: str
    needle: Needle


class MarkedText(BaseModel):
    # A text and the stretches of it that hold words of the query, in code points, in their
    # order and apart.
    text: str
    found: list[TextRange]


@cache
def folded(character: str) -> str:
    decomposed = unicodedata.normalize(COMPARISON_FORM, character)
    return "".join(part for part in decomposed if not unicodedata.combining(part)).casefold()


def tokens_of(text: str) -> list[Token]:
    tokens: list[Token] = []
    word_start: int | None = None
    # The gap after the text ends its last word.
    for at, character in enumerate(f"{text}{WORD_GAP}"):
        if is_word_character(character) and not is_unspaced_letter(character):
            word_start = at if word_start is None else word_start
            continue
        if word_start is not None:
            word = "".join(map(folded, text[word_start:at]))
            tokens.append(Token(word=word, start=word_start, end=at, unspaced=False))
            word_start = None
        if is_unspaced_letter(character):
            tokens.append(Token(word=folded(character), start=at, end=at + 1, unspaced=True))
    return tokens


def ending_word(piece: str) -> str:
    # The last run of letters, marks and numbers of a piece of a query.
    ending = piece.rstrip()
    for at in range(len(ending) - 1, -1, -1):
        if not is_word_character(ending[at]):
            return ending[at + 1 :]
    return ending


def is_word_start(piece: str) -> bool:
    # Whether the last piece of a part of a query is sought as the start of a word: a word of a
    # spaced writing that is long enough, as a word being typed is, and a lone letter of an
    # unspaced writing, which then finds the pairs it begins.
    if is_unspaced_letter(piece[-1]):
        return len(piece) == 1
    return len(ending_word(piece)) >= WORD_START_LETTERS


def sought_parts(query: str) -> list[SoughtPart]:
    # The parts of a query, each once, as they are sought: the pieces of each side by side, as
    # terms.query_parts gives them, the last as the start of a word where it may be one.
    parts = []
    for part in dict.fromkeys(query.split()):
        for pieces in query_parts(part):
            open_ended = is_word_start(pieces[-1])
            words = WORD_GAP.join(pieces)
            expression = f"{phrase(words)} {ANY_ENDING}" if open_ended else sought(words)
            needle = Needle(tokens=tokens_of(part), open_ended=open_ended)
            parts.append(SoughtPart(expression=expression, needle=needle))
    return parts[:MOST_PARTS]


def fits(token: Token, sought_token: Token, open_ended: bool) -> bool:
    if token.unspaced != sought_token.unspaced:
        return False
    if open_ended:
        return token.word.startswith(sought_token.word)
    return token.word == sought_token.word


def holds_at(tokens: list[Token], at: int, needle: Needle) -> bool:
    # Whether the text's words from the one at this place are the needle's. Letters of an
    # unspaced writing that stand side by side in the query stand so in the text too.
    last = len(needle.tokens) - 1
    for offset, sought_token in enumerate(needle.tokens):
        token = tokens[at + offset]
        if not fits(token, sought_token, needle.open_ended and offset == last):
            return False
        before = needle.tokens[offset - 1] if offset > 0 else None
        if (
            before is not None
            and sought_token.unspaced
            and before.unspaced
            and before.end == sought_token.start
            and tokens[at + offset - 1].end != token.start
        ):
            return False
    return True


def found_in(text: str, needles: list[Needle]) -> list[TextRange]:
    # Where the text holds the needles' words, the stretches that touch or overlap joined.
    tokens = tokens_of(text)
    stretches = sorted(
        (tokens[at].start, tokens[at + len(needle.tokens) - 1].end)
        for needle in needles
        for at in range(len(tokens) - len(needle.tokens) + 1)
        if holds_at(tokens, at, needle)
    )
    joined: list[TextRange] = []
    for start, end in stretches:
        if joined and start <= joined[-1].end:
            joined[-1] = TextRange(start=joined[-1].start, end=max(end, joined[-1].end))
        else:
            joined.append(TextRange(start=start, end=end))
    return joined


def sentences_of(text: str) -> list[TextRange]:
    # The sentences of a text, each without the white space around it; what holds no word goes
    # with none.
    ends = [match.end() for match in SENTENCE_END.finditer(text)]
    sentences = []
    start = 0
    for end in [*ends, len(text)]:
        stretch = text[start:end]
        first = start + len(stretch) - len(stretch.lstrip())
        last = start + len(stretch.rstrip())
        if has_word(text[first:last]):
            sentences.append(TextRange(start=first, end=last))
        start = end
    return sentences


def sentence_holding(text: str, found: list[TextRange]) -> TextRange:
    # The sentence that holds the first hit, or the first sentence where nothing was found; the
    # whole text where it has no sentence.
    sentences = sentences_of(text) or [TextRange(start=0, end=len(text))]
    if not found:
        return sentences[0]
    first = found[0].start
    return next((sentence for sentence in sentences if first < sentence.end), sentences[-1])


def parts_a_word(text: str, at: int) -> bool:
    # Whether a cut of the text at this place cuts a word of a spaced writing in two.
    return 0 < at < len(text) and all(
        is_word_character(character) and not is_unspaced_letter(character)
        for character in text[at - 1 : at + 1]
    )


def word_start_from(text: str, at: int, before: int) -> int:
    # Where a cut of the text at this place goes so as to begin a word: after the next space
    # within reach and before the place given; at this place where there is none.
    if not parts_a_word(text, at):
        return at
    space = SPACE.search(text, at, min(before, at + WORD_CUT_REACH))
    return at if space is None else space.end()


def word_end_by(text: str, at: int, after: int) -> int:
    # Where a cut of the text at this place goes so as to end a word: at the last space within
    # reach and after the place given; at this place where there is none.
    if not parts_a_word(text, at):
        return at
    spaces = [space.start() for space in SPACE.finditer(text, max(after, at - WORD_CUT_REACH), at)]
    return spaces[-1] if spaces else at


def excerpt(text: str, found: list[TextRange]) -> MarkedText:
    # The sentence that holds the first hit, with the hits in it marked; a long one is cut
    # around that hit, between words where they are spaced, and an ellipsis stands where the
    # text goes on.
    sentence = sentence_holding(text, found)
    start, end = sentence.start, sentence.end
    if end - start > EXCERPT_CHARACTERS:
        first = found[0] if found else TextRange(start=start, end=start)
        start = max(start, min(first.start - EXCERPT_LEAD, end - EXCERPT_CHARACTERS))
        end = word_end_by(text, start + EXCERPT_CHARACTERS, first.end)
        start = word_start_from(text, start, first.start)
    head = ELLIPSIS if start > 0 else ""
    tail = ELLIPSIS if end < len(text) else ""
    shift = len(head) - start
    return MarkedText(
        text=f"{head}{text[start:end]}{tail}",
        found=[
            TextRange(start=max(hit.start, start) + shift, end=min(hit.end, end) + shift)
            for hit in found
            if hit.start < end and start < hit.end
        ],
    )
