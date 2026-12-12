import re
from email.message import Message
from enum import StrEnum
from hashlib import sha256
from http import HTTPStatus
from pathlib import Path
from typing import Annotated, Literal, Self
from unicodedata import category
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    ValidationInfo,
    model_validator,
)

Offset = Annotated[
    int,
    Field(ge=0, description="A position in a block's text, counted in Unicode code points."),
]
BlockNumber = Annotated[
    int, Field(ge=0, description="The position of a block in its document, counted from 0.")
]
Depth = Annotated[
    int,
    Field(ge=0, description="How many lists enclose the list an item belongs to; 0 for none."),
]
PageNumber = Annotated[
    int, Field(ge=0, description="The position of a page in its file, counted from 0.")
]
PageFraction = Annotated[
    float,
    Field(ge=0, le=1, description="A distance across or down a page, as a part of its size."),
]
HeadingLevel = Annotated[int, Field(ge=1, le=6)]
Seconds = Annotated[
    float,
    Field(
        ge=0,
        allow_inf_nan=False,
        description="A length of time. A moment is the time from the start of its recording.",
    ),
]
# A speaker of a recording by the voice the speaker engine tells them by: it tells eight apart.
SpeakerId = Annotated[str, StringConstraints(pattern=r"^speaker_[0-7]$")]
SpeakerNumber = Annotated[
    int,
    Field(
        ge=1,
        description=(
            "The number a speaker goes by until they are named: their place, counted from 1, in"
            " the order in which the speakers of a document first speak."
        ),
    ),
]
# A media type as it is registered: a type and a subtype in lower case, with no parameters.
MEDIA_TYPE_PATTERN = r"^[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*$"
MediaType = Annotated[str, StringConstraints(pattern=MEDIA_TYPE_PATTERN)]

HTML_MEDIA_TYPE = "text/html"
PDF_MEDIA_TYPE = "application/pdf"
# How infonium fetches a source, a picture of a page or a feed: the user agent it gives, and
# the longest silence a server is allowed. What an answer declares its kind by, as written
# where nothing is declared, and what bytes are taken for when nothing tells their kind; the
# kinds of a web page, and those of a file that holds a recording, sound alone or sound with a
# picture.
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36 infonium/0.1"
)
FETCH_TIMEOUT_SECONDS = 20.0
CONTENT_TYPE = "content-type"
UNDECLARED = ""
UNKNOWN_MEDIA_TYPE = "application/octet-stream"
PAGE_MEDIA_TYPES = frozenset({HTML_MEDIA_TYPE, "application/xhtml+xml"})
RECORDING_MEDIA_TYPES = ("audio/", "video/")
# How the address of a web page begins. An address is told by its beginning, not parsed: one
# taken from a page may be malformed past it.
WEB_SCHEMES = ("http://", "https://")
# The kinds of picture that infonium keeps of a source: those that browsers show and that the
# pictures of web pages are served in, a region of a PDF's page being drawn in one of them.
PICTURE_MEDIA_TYPES = frozenset(
    {"image/jpeg", "image/png", "image/gif", "image/webp", "image/avif"}
)
# A picture whose sides are both shorter than this many pixels is an icon, an avatar or a
# spacer, and is not kept.
SMALL_PICTURE_SIDE = 96

RowSeparator = Literal["\n"]
CellSeparator = Literal["\t"]
ROW_SEPARATOR: RowSeparator = "\n"
CELL_SEPARATOR: CellSeparator = "\t"

WORD_GAP = " "
LINE_BREAK = "\n"
SOFT_HYPHEN = "\N{SOFT HYPHEN}"
# The marks that Chinese is punctuated with, where Latin script has a comma, a full stop, a
# colon, a semicolon, an exclamation mark and a question mark.
CHINESE_MARKS = (
    "\N{FULLWIDTH COMMA}\N{IDEOGRAPHIC FULL STOP}\N{FULLWIDTH COLON}\N{FULLWIDTH SEMICOLON}"
    "\N{FULLWIDTH EXCLAMATION MARK}\N{FULLWIDTH QUESTION MARK}"
)
# Chinese characters, kana, and the punctuation and full-width forms written with them. Text
# in these takes no space between words.
UNSPACED_CODE_POINTS = (
    range(0x2E80, 0x3100),
    range(0x3400, 0xA000),
    range(0xF900, 0xFB00),
    range(0xFF00, 0xFFF0),
    range(0x20000, 0x40000),
)
# A page that holds fewer words than this may hold no article of its own: it may be an
# opening, a shell that its scripts fill, or a page that a site answers with in place of the
# one asked for. A short post holds as little, so such a page is looked at again, not refused.
LITTLE_TEXT_WORDS = 200
TEXT_FIELD = "text"
PLACES_FIELD = "places"
PICTURE_FIELD = "picture"
SPEAKER_FIELD = "speaker"
NO_WORDS = "a part of a text holds at least one word"
# The general categories of the characters that show something: letters, numbers, punctuation and
# symbols; and the letters and symbols among them that are blank.
SHOWN_CATEGORIES = frozenset("LNPS")
BLANK_CHARACTERS = frozenset(
    "\N{HANGUL CHOSEONG FILLER}\N{HANGUL JUNGSEONG FILLER}\N{HANGUL FILLER}"
    "\N{HALFWIDTH HANGUL FILLER}\N{BRAILLE PATTERN BLANK}"
)
NO_NAME = "a speaker's name shows at least one character"
SPEAKER_NAME_LENGTH = 120
# What a speaker whose name nobody has told goes by.
NUMBERED_SPEAKER = "说话人 {number}"


class Style(StrEnum):
    STRONG = "strong"
    EMPHASIS = "emphasis"
    UNDERLINE = "underline"
    CODE = "code"
    SUBSCRIPT = "subscript"
    SUPERSCRIPT = "superscript"


class MarkKind(StrEnum):
    STYLE = "style"
    LINK = "link"
    FORMULA = "formula"


class Tagged(BaseModel):
    # A tag has a default so that construction need not repeat it; this keeps the protocol
    # listing the tag as always present, which is what a reader of the union switches on.
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)


class StyleMark(Tagged):
    kind: Literal[MarkKind.STYLE] = MarkKind.STYLE
    style: Style
    start: Offset
    end: Offset


class LinkMark(Tagged):
    kind: Literal[MarkKind.LINK] = MarkKind.LINK
    target: str
    start: Offset
    end: Offset


class FormulaMark(Tagged):
    # The range holds a formula as LaTeX writes it, not words: a reader may set it as a
    # formula, and a translation keeps it as it is.
    kind: Literal[MarkKind.FORMULA] = MarkKind.FORMULA
    start: Offset
    end: Offset


Mark = Annotated[StyleMark | LinkMark | FormulaMark, Field(discriminator="kind")]


class PlaceKind(StrEnum):
    PAGE = "page"
    TIME = "time"


class PagePlace(Tagged):
    # The box on a page that shows one part of a block's text, as a rule one line of it. The
    # page is the page as a viewer shows it, turned the way its file says, and the box is
    # measured from its top left corner. A box lies on its page: one that reaches past an edge
    # is cut by cutting its far edges as fractions of the page and taking its size from them,
    # which unlike cutting in the file's own units never leaves it a hair past the edge.
    kind: Literal[PlaceKind.PAGE] = PlaceKind.PAGE
    start: Offset
    end: Offset
    page: PageNumber
    left: PageFraction
    top: PageFraction
    width: PageFraction
    height: PageFraction

    @model_validator(mode="after")
    def on_its_page(self) -> Self:
        if self.left + self.width > 1 or self.top + self.height > 1:
            raise ValueError("a box lies on its page")
        return self


class TimePlace(Tagged):
    # The stretch in which one part of a block's text is spoken, in the recording that is
    # kept as the document's snapshot.
    kind: Literal[PlaceKind.TIME] = PlaceKind.TIME
    start: Offset
    end: Offset
    moment: Seconds
    duration: Seconds


# Where a part of a block's text sits in its source, beyond its place in the flow of the
# text. A web page has no such places; a paged file has boxes on its pages; a recording has
# stretches of time. An anchor is a range of a block's text and reaches the source through
# the places whose ranges overlap it. The places of one document are all of one kind, and
# that kind decides how a reader shows the source.
Place = Annotated[PagePlace | TimePlace, Field(discriminator="kind")]


def places_in_text(places: list[Place], validation: ValidationInfo) -> list[Place]:
    # A text that failed its own validation is absent here; its error is the one to report.
    if TEXT_FIELD not in validation.data:
        return places
    length = len(validation.data[TEXT_FIELD])
    for place in places:
        if not place.start <= place.end <= length:
            raise ValueError(f"a place covers {place.start} to {place.end} of {length} characters")
    return places


PlacesInText = Annotated[list[Place], AfterValidator(places_in_text)]


class BlockKind(StrEnum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    LIST_ITEM = "list_item"
    QUOTATION = "quotation"
    CODE = "code"
    TABLE = "table"
    FIGURE = "figure"


class Heading(Tagged):
    kind: Literal[BlockKind.HEADING] = BlockKind.HEADING
    level: HeadingLevel
    text: str
    marks: list[Mark]
    places: PlacesInText = []


class Paragraph(Tagged):
    # A paragraph of a recording whose speakers are told apart is spoken by one of them, or by
    # none.
    kind: Literal[BlockKind.PARAGRAPH] = BlockKind.PARAGRAPH
    text: str
    marks: list[Mark]
    places: PlacesInText = []
    speaker: SpeakerId | None = None


class ListItem(Tagged):
    # One list item may be several blocks, when a code block or a nested list interrupts its
    # text. The first carries the item's place in its list; the later ones continue it.
    kind: Literal[BlockKind.LIST_ITEM] = BlockKind.LIST_ITEM
    ordered: bool
    depth: Depth
    position: Annotated[int, Field(ge=1)]
    continues: bool
    text: str
    marks: list[Mark]
    places: PlacesInText = []


class Quotation(Tagged):
    kind: Literal[BlockKind.QUOTATION] = BlockKind.QUOTATION
    text: str
    marks: list[Mark]
    places: PlacesInText = []


class Code(Tagged):
    kind: Literal[BlockKind.CODE] = BlockKind.CODE
    text: str
    places: PlacesInText = []


class Table(Tagged):
    # The text holds every cell, rows split by one separator and cells by the other, so a
    # character range addresses table text the same way as any other block's text. The
    # block carries both separators so that a reader need not know them in advance.
    kind: Literal[BlockKind.TABLE] = BlockKind.TABLE
    text: str
    row_separator: RowSeparator = ROW_SEPARATOR
    cell_separator: CellSeparator = CELL_SEPARATOR
    places: PlacesInText = []


PictureSide = Annotated[int, Field(gt=0, description="A length across a picture, in pixels.")]


class KeptPicture(BaseModel):
    # A picture that the library keeps of a figure, under the name its bytes hash to, with
    # the kind and the size of those bytes.
    name: str
    media_type: MediaType
    width: PictureSide
    height: PictureSide


class Figure(Tagged):
    # A picture of the source and the words that describe it. The source is the address a web
    # page gives the picture, and empty for a picture drawn from a region of a PDF's page; the
    # picture is the one the library keeps, where it keeps one.
    kind: Literal[BlockKind.FIGURE] = BlockKind.FIGURE
    source: str
    text: str
    picture: KeptPicture | None = None
    places: PlacesInText = []


Block = Annotated[
    Heading | Paragraph | ListItem | Quotation | Code | Table | Figure,
    Field(discriminator="kind"),
]

BLOCKS = TypeAdapter(list[Block])


def of_one_place_kind(blocks: list[Block]) -> list[Block]:
    if len({place.kind for block in blocks for place in block.places}) > 1:
        raise ValueError("the places of one document are all of one kind")
    return blocks


DocumentBlocks = Annotated[list[Block], Field(min_length=1), AfterValidator(of_one_place_kind)]


def shown_name(name: str) -> str:
    if not any(
        category(character)[0] in SHOWN_CATEGORIES and character not in BLANK_CHARACTERS
        for character in name
    ):
        raise ValueError(NO_NAME)
    return WORD_GAP.join(name.split())


SpeakerName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=SPEAKER_NAME_LENGTH),
    AfterValidator(shown_name),
]


class Speaker(BaseModel):
    # A speaker goes by a number until a name is recognised of them in what is said, or the reader
    # gives them one.
    name: SpeakerName
    numbered: bool


class ToldFailure(Exception):
    # A failure that infonium words itself, and what a reader other than the admin is told of
    # it: the reason itself, or, where the reason names something of this machine or its
    # services, as an engine's address, what a service answered or what a program wrote, the
    # shorter form given, which names none of it.
    def __init__(self, reason: str, shared: str | None = None) -> None:
        super().__init__(reason)
        self.shared = reason if shared is None else shared


class UnreadableSource(ToldFailure):
    pass


# What a reader is told of a source that holds more than a bound of its fetch allows, and of
# one whose fetch outlasts the time it is allowed.
OVERSIZE_SOURCE = "{source} holds more than infonium fetches"
OVERDUE_SOURCE = "{source} takes longer than infonium waits"
# What a reader is told of a page in which the extractor finds no text, of an address that
# answered with an error status, of a site that answered with a check in place of the page
# asked for, and of a page whose loading a change of this machine's network broke off.
NO_TEXT = "no readable text at {source}"
ERROR_STATUS = "{source} answered {status}"
TURNED_AWAY = "{site} turned infonium away with a check in place of the page"
BROKEN_OFF_SOURCE = "the network of this machine changed while {source} was loading"
STATUS_NAMES = {status.value: f"{status.value} {status.phrase}" for status in HTTPStatus}
# What a reader is told of an address that leads off the public internet, itself or through
# a redirect, a page or a feed: infonium fetches from public addresses alone, and names no
# address but the one the reader gave.
NOT_PUBLIC_SOURCE = "{source} leads to an address that is not on the public internet"
# What a reader other than the admin is told of it, and of a name that has no address and a
# connection that failed, alike: told apart, they would tell which names this machine's
# networks hold.
UNREACHABLE = "{source} could not be reached"
# What a reader other than the admin is told of a fetch of the address they gave that failed
# otherwise, whose reason is in words that are not infonium's.
UNFETCHED = "{source} could not be fetched; infonium's log holds why"


def declared_media_type(declared: str) -> str:
    # The kind a server or a file name gives, without its parameters; a kind that is not
    # given, or not written as a media type, tells nothing.
    header = Message()
    header[CONTENT_TYPE] = declared
    named = header.get_content_type() if declared else UNKNOWN_MEDIA_TYPE
    return named if re.fullmatch(MEDIA_TYPE_PATTERN, named) else UNKNOWN_MEDIA_TYPE


def is_recording(media_type: str) -> bool:
    return media_type.startswith(RECORDING_MEDIA_TYPES)


def status_name(status: int) -> str:
    # A status is told by its number and the name HTTP gives it; a number that HTTP leaves
    # unnamed, such as one a single service made up, is told by itself.
    return STATUS_NAMES.get(status, str(status))


def error_status(source: str, status: int) -> str:
    return ERROR_STATUS.format(source=source, status=status_name(status))


def turned_away(asked: str) -> str:
    # The site is named by the host of the address a person asked for, the one they know,
    # whichever host served the check.
    return TURNED_AWAY.format(site=urlsplit(asked).hostname)


def error_text(error: BaseException) -> str:
    # What an error says, and the name of its kind where it says nothing but spaces and line
    # breaks.
    said = str(error)
    return said if said.strip() else type(error).__name__


def is_small_picture(width: int, height: int) -> bool:
    return width < SMALL_PICTURE_SIDE and height < SMALL_PICTURE_SIDE


class ExtractedPicture(BaseModel):
    # A picture that a reading found for one figure block of what it extracted: a file in the
    # reading's folder, which the library keeps with the document.
    block: BlockNumber
    file: Path
    media_type: MediaType
    width: PictureSide
    height: PictureSide


class Extracted(BaseModel):
    # What an extractor makes of one source, before it is kept as a document. An extractor
    # that finds nothing to read raises UnreadableSource. The pictures are those found for its
    # figure blocks, one at most for each.
    title: str
    blocks: DocumentBlocks
    pictures: list[ExtractedPicture] = []

    @model_validator(mode="after")
    def of_its_figures(self) -> Self:
        numbers = [picture.block for picture in self.pictures]
        if len(set(numbers)) < len(numbers):
            raise ValueError("a figure block has one picture at most")
        for number in numbers:
            if number >= len(self.blocks) or not isinstance(self.blocks[number], Figure):
                raise ValueError(f"block {number} is no figure of the extracted blocks")
        return self


class Document(BaseModel):
    # The speakers are those its paragraphs name, with the names they go by, which may change:
    # they are no part of what the document is.
    id: str
    item_id: str
    extractor: str
    snapshot: str
    archive_url: str | None = None
    # Older archives named a capture without recording which bytes had been verified.
    verified_snapshot: str | None = Field(default=None, exclude_if=lambda value: value is None)
    media_type: MediaType
    blocks: DocumentBlocks
    speakers: dict[SpeakerId, Speaker] = {}

    @model_validator(mode="after")
    def lists_its_speakers(self) -> Self:
        if self.speakers.keys() != set(speakers_of(self.blocks)):
            raise ValueError("a document's speakers are those its paragraphs name")
        return self


def speakers_of(blocks: list[Block]) -> list[SpeakerId]:
    # Who speaks the paragraphs, in the order in which they first do.
    speaking = [block.speaker for block in blocks if isinstance(block, Paragraph)]
    return list(dict.fromkeys(speaker for speaker in speaking if speaker is not None))


def speaker_numbers(blocks: list[Block]) -> dict[SpeakerId, SpeakerNumber]:
    # The number each speaker of a document's paragraphs goes by until they are named.
    return {speaker: number for number, speaker in enumerate(speakers_of(blocks), start=1)}


def numbered_speakers(blocks: list[Block]) -> dict[SpeakerId, Speaker]:
    # The speakers of a document's paragraphs, each going by their number.
    return {
        speaker: Speaker(name=NUMBERED_SPEAKER.format(number=number), numbered=True)
        for speaker, number in speaker_numbers(blocks).items()
    }


def document_of(
    item_id: str, extractor: str, snapshot: str, media_type: str, blocks: list[Block]
) -> Document:
    # A block without places is hashed as blocks were before they had any, and a paragraph that
    # names no speaker without one, so a source that was kept then is the same document when it is
    # read again. A figure's picture is no part of what a document is, as its snapshot is not: a
    # page whose pictures arrive in other bytes is the same document, and one kept before pictures
    # were kept is the same too.
    left_out: dict[int, set[str]] = {}
    for number, block in enumerate(blocks):
        fields = set() if block.places else {PLACES_FIELD}
        if isinstance(block, Figure):
            fields.add(PICTURE_FIELD)
        if isinstance(block, Paragraph) and block.speaker is None:
            fields.add(SPEAKER_FIELD)
        if fields:
            left_out[number] = fields
    hashed = BLOCKS.dump_json(blocks, exclude=left_out)
    return Document(
        id=sha256(b"\n".join([item_id.encode(), extractor.encode(), hashed])).hexdigest(),
        item_id=item_id,
        extractor=extractor,
        snapshot=snapshot,
        media_type=media_type,
        blocks=blocks,
        speakers=numbered_speakers(blocks),
    )


class TextRange(BaseModel):
    start: Offset
    end: Offset


class Joined(BaseModel):
    text: str
    ranges: list[TextRange]


def is_unspaced(character: str) -> bool:
    return any(ord(character) in code_points for code_points in UNSPACED_CODE_POINTS)


def word_count(blocks: list[Block]) -> int:
    return words_in(WORD_GAP.join(block.text for block in blocks))


def words_in(text: str) -> int:
    # Words are counted as a reader would count them in each script: a run of letters between
    # spaces, and every character of a script that is written without spaces.
    unspaced = sum(map(is_unspaced, text))
    spaced = "".join(WORD_GAP if is_unspaced(character) else character for character in text)
    return unspaced + len(spaced.split())


def seams(parts: list[str]) -> list[str]:
    # What stands before each of the parts of one text that arrive apart, the way the text
    # would be written: nothing before the first, and one space before each other part, but
    # none where either side is written without spaces, and none after a part that ends in a
    # soft hyphen, which marks a word that goes on in the next part.
    return [
        WORD_GAP
        if earlier
        and not earlier.endswith(SOFT_HYPHEN)
        and not is_unspaced(earlier[-1])
        and not is_unspaced(later[0])
        else ""
        for earlier, later in zip(["", *parts], parts, strict=False)
    ]


def put_together(parts: list[str]) -> str:
    # The parts of one text, each after its seam. The soft hyphen that joins a part to the
    # next is dropped; the last part keeps its own, for a word that goes on after the text.
    kept = [part.removesuffix(SOFT_HYPHEN) for part in parts[:-1]] + parts[-1:]
    return "".join(f"{seam}{part}" for seam, part in zip(seams(parts), kept, strict=True))


def on_one_line(part: str) -> str:
    # One part of a text as it would be written on one line: runs of spaces become one space,
    # and the lines of the part are put together as parts are. A part may end in a soft
    # hyphen, for a word that goes on in the next part.
    lines = [WORD_GAP.join(line.split()) for line in part.splitlines()]
    return put_together([line for line in lines if line])


def has_words(part: str) -> bool:
    return bool(on_one_line(part).removesuffix(SOFT_HYPHEN))


def flowed(part: str) -> str:
    # A part of a text on one line; a part with no words is refused.
    if not has_words(part):
        raise ValueError(NO_WORDS)
    return on_one_line(part)


def joined(parts: list[str]) -> Joined:
    # Parts of one text that arrive apart, such as the lines of a paragraph or the utterances
    # of a speaker, put together; each part gets the range of the text that holds its words.
    words = [flowed(part) for part in parts]
    ranges: list[TextRange] = []
    end = 0
    for seam, part_words in zip(seams(words), words, strict=True):
        start = end + len(seam)
        end = start + len(part_words.removesuffix(SOFT_HYPHEN))
        ranges.append(TextRange(start=start, end=end))
    return Joined(text=put_together(words).removesuffix(SOFT_HYPHEN), ranges=ranges)


def tabled(rows: list[list[str]]) -> str:
    # The text of a table whose rows hold these cells. A row in which no cell says anything
    # is left out.
    return ROW_SEPARATOR.join(CELL_SEPARATOR.join(cells) for cells in rows if any(cells))
