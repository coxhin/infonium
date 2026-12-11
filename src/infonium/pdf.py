import io
import logging
import math
import re
import shutil
import threading
import time
import unicodedata
from itertools import accumulate, pairwise
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

import pikepdf
from lxml import html
from PIL import Image
from pydantic import BaseModel

from infonium import figure_text
from infonium.document import (
    LINE_BREAK,
    SOFT_HYPHEN,
    WORD_GAP,
    Block,
    BlockNumber,
    Code,
    Extracted,
    ExtractedPicture,
    Figure,
    FormulaMark,
    Heading,
    ListItem,
    Mark,
    PageFraction,
    PageNumber,
    PagePlace,
    Paragraph,
    Place,
    Style,
    StyleMark,
    Table,
    UnreadableSource,
    error_text,
    has_words,
    is_small_picture,
    joined,
    tabled,
)
from infonium.font_metrics import measured_file
from infonium.mineru import (
    Box,
    CodeBody,
    FileToParse,
    FormulaSpan,
    Group,
    Line,
    Member,
    OwnParagraph,
    ParsedPage,
    ParsedPages,
    PictureBody,
    PicturePages,
    RegionType,
    ReportWindow,
    TableBody,
    Text,
    TextSpan,
    Title,
    UnparsedFile,
    parsed_pages,
    word_lines,
)
from infonium.pdfium import (
    DRAWING_FAILURES,
    WHOLE_TURN,
    PageEdges,
    Quarters,
    StoredFile,
    file_extent,
    open_page,
    stored_file,
    upright_file,
)
from infonium.plain_letters import PLAIN_FORM, plain_letters_file

EXTRACTOR = "pdf/1"
# Each invocation releases its engine process and intermediate files before the next.
PAGES_PER_WINDOW = 64
MUPDF_IN_USE = threading.Lock()
# The file in the folder that the engine is given when the PDF turns a page.
UPRIGHT_COPY = "upright.pdf"
# The file in the folder that the engine is given when a font of the PDF says its letters
# reach less far than they do.
MEASURED_COPY = "measured.pdf"
# The file in the folder that the engine is given when a font of the PDF says a letter is one
# of the mathematical alphabets.
PLAIN_COPY = "plain.pdf"
# The language model that recognises the words of a page read as a picture writes them the
# way Markdown is written, where a dollar sign would open a formula: after a backslash.
DOLLAR = "$"
ESCAPED_DOLLAR = rf"\{DOLLAR}"
# By how many quarters, clockwise, a page is turned for lines written downwards to lie as
# lines written across do: read from the left, one under the other, the rightmost first.
LAID_ACROSS: Quarters = 3
# A tall first letter is about as wide as it is high, and a line of words many times wider:
# a detected line no more than this many times as wide as it is high is taken for a letter.
LETTER_WIDTHS = 2
# A picture or a chart is kept as a picture of the region of its page it stands in, drawn alone
# at two pixels a point, 144 to the inch, and written as WebP into a folder of the reading's
# own, under the number of its figure's block. WebP holds a picture no wider and no higher than
# so many pixels. A side of a region comes out less than 2 pixels longer than its points times
# the scale, its ends being rounded to whole pixels.
PICTURE_SCALE = 2
PICTURE_FORMAT = "WEBP"
PICTURE_MEDIA_TYPE = "image/webp"
PICTURE_SUFFIX = ".webp"
PICTURE_QUALITY = 85
PICTURES_FOLDER = "pictures"
WEBP_LONGEST_SIDE = 16383
ROUNDED_SIDE = 2
# What encoding a drawing as WebP, in memory, can raise: ValueError where Pillow's encoder
# refuses it, OSError where the encoder gives nothing back, and MemoryError. A picture whose
# drawing or encoding fails is lost, and its reading goes on; writing it to the disk is not
# among these, and a failure there fails the reading.
ENCODING_FAILURES = (ValueError, OSError, MemoryError)
# What the log says of such a picture: the page, counted from 1, the region's left, top, right
# and bottom edges in points from the page's top left corner, and what failed.
UNDRAWN = (
    "a figure on page %d is left without a picture: drawing or encoding its region %s failed: %s"
)
# The engine's box of a picture has whole points for edges, and may end a point or two inside
# the drawing, through a frame or a label. A picture takes in up to this many points of its
# page past each side of the box, no further than halfway to any other box beyond that side,
# so that two pictures close together, or a picture and its caption, take nothing of each
# other.
PICTURE_MARGIN = 2.0

# What a program writes as the title when it is given none: the name of the file it printed.
FILE_SUFFIXES = (".doc", ".docx", ".dvi", ".indd", ".odt", ".pdf", ".ppt", ".pptx", ".ps")
HYPHEN = "-"
HYPHENS = f"{HYPHEN}\N{HYPHEN}"
# A run of letters and digits.
LETTERS = r"[^\W_]+"
LETTER_RUN = re.compile(LETTERS)
WORD = re.compile(rf"{LETTERS}(?:{HYPHEN}{LETTERS})*")
BROKEN_END = re.compile(rf"({LETTERS})[{HYPHENS}]$")
SCRIPT_STYLES = {"sub": Style.SUBSCRIPT, "sup": Style.SUPERSCRIPT}
SCRIPT = re.compile(rf"<({'|'.join(SCRIPT_STYLES)})>(.*?)</\1>", re.DOTALL)
# The ligatures that begin with an f (ff, fi, fl, ffi, ffl), by the code points that stand
# for them, with their letters written out.
LIGATURES = {code: unicodedata.normalize(PLAIN_FORM, chr(code)) for code in range(0xFB00, 0xFB05)}
BULLETS = (
    "\N{BULLET}\N{WHITE BULLET}\N{TRIANGULAR BULLET}\N{HYPHEN BULLET}\N{BULLET OPERATOR}"
    "\N{MIDDLE DOT}\N{BLACK SMALL SQUARE}\N{WHITE SMALL SQUARE}\N{BLACK SQUARE}\N{WHITE SQUARE}"
    "\N{BLACK CIRCLE}\N{WHITE CIRCLE}\N{BLACK DIAMOND}\N{WHITE DIAMOND}"
)
OPENING_BRACKETS = "(\N{FULLWIDTH LEFT PARENTHESIS}"
# The marks that close a number where the script is written without spaces.
UNSPACED_CLOSERS = "\N{FULLWIDTH RIGHT PARENTHESIS}\N{IDEOGRAPHIC COMMA}\N{FULLWIDTH FULL STOP}"
# The first word of a list item: a bullet or a hyphen, or a number from 1 that a full stop or
# a bracket closes. It stands alone, except before a closing mark that needs no space.
ITEM_MARKER = re.compile(
    rf"(?:[{BULLETS}{HYPHEN}]$"
    rf"|[{OPENING_BRACKETS}]?(?P<number>[1-9]\d{{0,2}})(?:[.)]$|[{UNSPACED_CLOSERS}]))"
)
TABLE_ROWS = ".//tr[not(ancestor::td or ancestor::th)]"
ROW_CELLS = "./td | ./th"
COLUMN_SPAN = "colspan"
ROW_SPAN = "rowspan"
ONE_CELL = "1"


logger = logging.getLogger(__name__)


class Piece(BaseModel):
    # Words of one line that are set alike, or that make one formula. A word that ends in a
    # soft hyphen goes on in the word after it, with no gap between the two.
    words: list[str]
    styles: list[Style]
    formula: bool


class Area(BaseModel):
    page: PageNumber
    left: PageFraction
    top: PageFraction
    width: PageFraction
    height: PageFraction


class ShownLine(BaseModel):
    # One line of a block's words as the engine gives it, and the box that shows them on its
    # page as the engine read it: in a file read as pictures, a whole region.
    pieces: list[Piece]
    area: Area


class Flow(BaseModel):
    text: str
    marks: list[Mark]
    places: list[Place]


class PdfReading(BaseModel):
    # The blocks read from a PDF, and for each figure among them, by the number of its block,
    # the region its picture is drawn from, on its page as the PDF shows it.
    blocks: list[Block]
    figures: dict[BlockNumber, Area]


class PdfFindings(BaseModel):
    # What the reading of a whole PDF finds that the reading of any one line of it needs:
    # the words the file shows whole; whether the engine read it as pictures; the pages
    # whose characters stand straight; by how many quarters, clockwise, the PDF shows each
    # page turned from the way the engine read it; the words that the text layer of each
    # page holds, none in a file read as pictures; how many times its width each page is
    # high, as the engine read it; and the boxes of the lines the engine detected on each
    # page apart from the words, none in a file read from its text layer.
    whole_words: frozenset[str]
    from_pictures: bool
    straight: frozenset[PageNumber]
    turned: list[Quarters]
    spellings: dict[PageNumber, frozenset[str]]
    proportions: dict[PageNumber, float]
    line_boxes: dict[PageNumber, list[Area]]


def words_of(text: str) -> list[str]:
    return [word for word in text.split() if has_words(word)]


def respelled(letters: str, spelled: frozenset[str]) -> str:
    # The engine keeps only the first letter of a ligature: "different" set with the ligature
    # ff comes out as "diferent". Letters that the page's text layer does not hold are written
    # as the layer writes them, where that differs only in such a ligature written out.
    if letters in spelled:
        return letters
    found = {
        f"{letters[:at]}{whole}{letters[at + 1 :]}"
        for at, letter in enumerate(letters)
        for whole in LIGATURES.values()
        if whole[0] == letter
    } & spelled
    match sorted(found):
        case [whole]:
            return whole
        case _:
            return letters


def span_pieces(span: TextSpan | FormulaSpan, spelled: frozenset[str]) -> list[Piece]:
    if isinstance(span, FormulaSpan):
        words = words_of(span.content)
        return [Piece(words=words, styles=[], formula=True)] if words else []
    content = LETTER_RUN.sub(lambda letters: respelled(letters.group(), spelled), span.content)
    runs: list[tuple[str, list[Style]]] = []
    run_start = 0
    for script in SCRIPT.finditer(content):
        runs.append((content[run_start : script.start()], []))
        runs.append((script.group(2), [SCRIPT_STYLES[script.group(1)]]))
        run_start = script.end()
    runs.append((content[run_start:], []))
    pieces: list[Piece] = []
    # A run that touches the next one, such as a word and the mark set above it, goes on in
    # it; after the last run of a span comes a gap.
    for (run, styles), (after, _) in pairwise([*(run for run in runs if run[0]), (WORD_GAP, [])]):
        if words := words_of(run):
            touching = not (run[-1].isspace() or after[0].isspace())
            last = f"{words[-1]}{SOFT_HYPHEN if touching else ''}"
            pieces.append(Piece(words=[*words[:-1], last], styles=styles, formula=False))
    return pieces


def line_pieces(line: Line, spelled: frozenset[str]) -> list[Piece]:
    return [piece for span in line.spans for piece in span_pieces(span, spelled)]


def line_code(line: Line) -> str:
    return WORD_GAP.join(SCRIPT.sub(r"\2", span.content) for span in line.spans)


def fraction(distance: float, size: float) -> float:
    return min(1.0, max(0.0, distance / size))


def area(page: ParsedPage, box: Box) -> Area:
    # The far edges are cut to the page as fractions of it, and the size is taken from them.
    width, height = page.page_size
    left_edge, top_edge, right_edge, bottom_edge = box
    left, top = fraction(left_edge, width), fraction(top_edge, height)
    return Area(
        page=page.page_idx,
        left=left,
        top=top,
        width=fraction(right_edge, width) - left,
        height=fraction(bottom_edge, height) - top,
    )


def quarter_turned(where: Area, quarters: Quarters) -> Area:
    # A box on a page, on the same page turned clockwise by some quarters.
    right, bottom = where.left + where.width, where.top + where.height
    match quarters:
        case 1:
            return Area(
                page=where.page,
                left=1 - bottom,
                top=where.left,
                width=where.height,
                height=where.width,
            )
        case 2:
            return Area(
                page=where.page,
                left=1 - right,
                top=1 - bottom,
                width=where.width,
                height=where.height,
            )
        case 3:
            return Area(
                page=where.page,
                left=where.top,
                top=1 - right,
                width=where.height,
                height=where.width,
            )
        case _:
            return where


def turned_back(where: Area, findings: PdfFindings) -> Area:
    # A box on a page as the engine read it, on the same page as its PDF shows it.
    return quarter_turned(where, findings.turned[where.page])


def placed(where: Area, start: int, end: int) -> PagePlace:
    return PagePlace(
        start=start,
        end=end,
        page=where.page,
        left=where.left,
        top=where.top,
        width=where.width,
        height=where.height,
    )


def as_printed(line: Line) -> Line:
    # A line of running words that the language model recognised, with its dollar signs as
    # the page prints them. A listing is not such a line: there the model writes every
    # character as it stands.
    return line.model_copy(
        update={
            "spans": [
                span.model_copy(update={"content": span.content.replace(ESCAPED_DOLLAR, DOLLAR)})
                if isinstance(span, TextSpan)
                else span
                for span in line.spans
            ]
        }
    )


def shown_lines(page: ParsedPage, lines: list[Line], findings: PdfFindings) -> list[ShownLine]:
    return [
        ShownLine(pieces=pieces, area=area(page, line.bbox))
        for line in (map(as_printed, lines) if findings.from_pictures else lines)
        if (pieces := line_pieces(line, findings.spellings[page.page_idx]))
    ]


def worded(lines: list[ShownLine], findings: PdfFindings) -> bool:
    # Of a drawing or an ornament the engine's language model writes marks: a square for each
    # window of a drawn carriage, the stars of a rule between two paragraphs. So lines read
    # from pictures hold words only when one of them holds a letter or a digit.
    words = [word for line in lines for piece in line.pieces for word in piece.words]
    read = any(character.isalnum() for word in words for character in word)
    return bool(words) and (read or not findings.from_pictures)


def whole_words(
    pages: list[ParsedPage], spellings: dict[PageNumber, frozenset[str]]
) -> frozenset[str]:
    # The first and the last word of a line are left out: either may be half of a word that
    # a line break has cut.
    lines = [
        (page.page_idx, line)
        for page in pages
        for region in [*page.preproc_blocks, *page.discarded_blocks]
        for line in word_lines(region)
    ]
    whole: set[str] = set()
    for number, line in lines:
        words = [word for piece in line_pieces(line, spellings[number]) for word in piece.words]
        for word in WORD.findall(WORD_GAP.join(words).casefold())[1:-1]:
            whole.update([word, *word.split(HYPHEN)])
    return frozenset(whole)


def breaks_word(head: str, tail: str, known: frozenset[str]) -> bool:
    # A hyphen at a line end either breaks one word or belongs to a compound, and the
    # document itself is asked which: the word without the hyphen found whole elsewhere is
    # a broken word; the word with it, or both halves as words of their own, is a compound.
    # A word found in neither form is taken as broken when it goes on in lower case.
    whole, compound = f"{head}{tail}".casefold(), f"{head}{HYPHEN}{tail}".casefold()
    if whole in known:
        return True
    if compound in known or {head.casefold(), tail.casefold()} <= known:
        return False
    return tail[0].islower()


def line_end(last: str, first: str, known: frozenset[str]) -> str:
    # The last word of a line, marked with a soft hyphen when it goes on in the next line:
    # in place of the hyphen that breaks a word, after the hyphen of a compound.
    head, tail = BROKEN_END.search(last), LETTER_RUN.match(first)
    if not head or not tail:
        return last
    if breaks_word(head.group(1), tail.group(), known):
        return f"{last[:-1]}{SOFT_HYPHEN}"
    return f"{last}{SOFT_HYPHEN}"


def lies_in(box: Area, where: Area) -> bool:
    # Whether the middle of a box lies in another.
    from_left, from_top = box.left + box.width / 2, box.top + box.height / 2
    return (
        where.left <= from_left <= where.left + where.width
        and where.top <= from_top <= where.top + where.height
    )


def in_one_row(box: Area, other: Area) -> bool:
    # The boxes of two lines stand in one row when their middles are less than half the
    # height of the less tall one apart.
    apart = abs(box.top + box.height / 2 - other.top - other.height / 2)
    return apart < min(box.height, other.height) / 2


def in_reading_order(boxes: list[Area]) -> list[Area]:
    # The boxes of the lines detected in one region, in the order the lines are read: from
    # the top down, and from the left where several stand in one row. A line with a wide gap
    # in it is detected as two, and on a page scanned askew the right one may stand higher
    # than the left. A tall first letter comes before the lines it is set into, or after the
    # first of them where that line's top stands a little higher.
    rows: list[list[Area]] = []
    for box in sorted(boxes, key=lambda box: box.top):
        if rows and in_one_row(box, rows[-1][-1]):
            rows[-1].append(box)
        else:
            rows.append([box])
    return [box for row in rows for box in sorted(row, key=lambda box: box.left)]


def line_places(where: Area, start: int, end: int, findings: PdfFindings) -> list[Place]:
    # Where on its page the words of a line stand, which are this range of their block's
    # text: in the line's own box, unless lines were detected apart from the words inside
    # it. Then the words are spread over those lines as they are read. A line takes a share
    # of the characters as large as its share of the lines' lengths. A tall first letter is
    # detected as a line of its own, about as wide as it is high and as tall as several
    # lines: it counts as so many times shorter. That is an estimate, which puts the end of
    # a line a few characters off; a line so short that no character falls to it gets no
    # place.
    within = [box for box in findings.line_boxes[where.page] if lies_in(box, where)]
    if not within:
        return [placed(turned_back(where, findings), start, end)]
    # Lines written downwards are taller than they are wide. They are laid across, and each
    # place is stood up again where its line stands. Widths and heights are parts of the
    # page's own, so a height is measured in widths by the page's proportion.
    proportion = findings.proportions[where.page]
    downwards = proportion * sum(box.height for box in within) > sum(box.width for box in within)
    laid = LAID_ACROSS if downwards else 0
    boxes = in_reading_order([quarter_turned(box, laid) for box in within])
    in_widths = 1 / proportion if downwards else proportion
    usual = median(box.height for box in boxes)
    lengths = [
        box.width / max(1, round(box.height / usual))
        if box.width <= LETTER_WIDTHS * box.height * in_widths
        else box.width
        for box in boxes
    ]
    reached = list(accumulate(lengths))
    edges = [start, *(start + round((end - start) * reach / reached[-1]) for reach in reached)]
    stood = (WHOLE_TURN - laid) % WHOLE_TURN
    return [
        placed(turned_back(quarter_turned(box, stood), findings), first, last)
        for box, (first, last) in zip(boxes, pairwise(edges), strict=True)
        if first < last
    ]


def flow(lines: list[ShownLine], findings: PdfFindings) -> Flow:
    # Every word is a part of its own, so that the words of one line are joined by the same
    # rule as two lines are.
    line_words = [[word for piece in line.pieces for word in piece.words] for line in lines]
    known = findings.whole_words
    ends = [line_end(words[-1], after[0], known) for words, after in pairwise(line_words)]
    together = joined(
        [
            word
            for words, end in zip(line_words, [*ends, line_words[-1][-1]], strict=True)
            for word in [*words[:-1], end]
        ]
    )
    marks: list[Mark] = []
    places: list[Place] = []
    next_word = 0
    for line in lines:
        first_word = next_word
        # The engine tells what is set above or below the line by where a character sits in
        # its line, which it measures rightly only for characters that stand at exactly no
        # angle. So its word for it is taken only on a page whose characters stand straight.
        believed = line.area.page in findings.straight
        for piece in line.pieces:
            last_word = next_word + len(piece.words) - 1
            start, end = together.ranges[next_word].start, together.ranges[last_word].end
            marks.extend(
                StyleMark(style=style, start=start, end=end) for style in piece.styles if believed
            )
            if piece.formula:
                marks.append(FormulaMark(start=start, end=end))
            next_word = last_word + 1
        start, end = together.ranges[first_word].start, together.ranges[next_word - 1].end
        places.extend(line_places(line.area, start, end, findings))
    return Flow(text=together.text, marks=marks, places=places)


def paragraphs(lines: list[ShownLine], findings: PdfFindings) -> list[Block]:
    if not worded(lines, findings):
        return []
    flowing = flow(lines, findings)
    return [Paragraph(text=flowing.text, marks=flowing.marks, places=flowing.places)]


def formulas(lines: list[ShownLine], findings: PdfFindings) -> list[Block]:
    # A formula set apart from the text is a paragraph that one formula mark covers whole,
    # however many lines the engine gave it in.
    if not worded(lines, findings):
        return []
    flowing = flow(lines, findings)
    whole = FormulaMark(start=0, end=len(flowing.text))
    return [Paragraph(text=flowing.text, marks=[whole], places=flowing.places)]


def headings(region: Title, page: ParsedPage, findings: PdfFindings) -> list[Block]:
    lines = shown_lines(page, region.lines, findings)
    if not worded(lines, findings):
        return []
    flowing = flow(lines, findings)
    return [
        Heading(level=region.level, text=flowing.text, marks=flowing.marks, places=flowing.places)
    ]


def bullet_position(earlier: list[Block]) -> int:
    # A picture drawn between two items of a list, as one beside the items of a slide, does
    # not end it: the item after it goes on from the item before it.
    match next((block for block in reversed(earlier) if not isinstance(block, Figure)), None):
        case ListItem(ordered=False, position=position):
            return position + 1
        case _:
            return 1


def items_or_paragraphs(
    lines: list[ShownLine], findings: PdfFindings, earlier: list[Block]
) -> list[Block]:
    # The engine does not tell lists apart: it finds each item as a text of its own. A text
    # that starts with a bullet or a number is taken as an item, and loses that marker, which
    # a reader draws again from what the item says of itself.
    if not worded(lines, findings):
        return []
    first = lines[0].pieces[0]
    marker = ITEM_MARKER.match(first.words[0])
    if not marker:
        return paragraphs(lines, findings)
    rest = [*words_of(first.words[0][marker.end() :]), *first.words[1:]]
    kept = [first.model_copy(update={"words": rest})] if rest else []
    pieces = [*kept, *lines[0].pieces[1:]]
    item = [*([ShownLine(pieces=pieces, area=lines[0].area)] if pieces else []), *lines[1:]]
    if not item:
        return []
    flowing = flow(item, findings)
    number = marker.group("number")
    return [
        ListItem(
            ordered=bool(number),
            depth=0,
            position=int(number) if number else bullet_position(earlier),
            continues=False,
            text=flowing.text,
            marks=flowing.marks,
            places=flowing.places,
        )
    ]


def grid_rows(markup: str) -> list[list[str]]:
    # A cell that spans rows or columns leaves empty cells where it reaches, so that every
    # cell stays under its own column.
    grid: dict[tuple[int, int], str] = {}
    for row_number, row in enumerate(html.fromstring(markup).xpath(TABLE_ROWS)):
        column = 0
        for cell in row.xpath(ROW_CELLS):
            while (row_number, column) in grid:
                column += 1
            reach = range(column, column + int(cell.get(COLUMN_SPAN, ONE_CELL)))
            for below in range(row_number, row_number + int(cell.get(ROW_SPAN, ONE_CELL))):
                grid.update({(below, across): "" for across in reach})
            grid[row_number, column] = WORD_GAP.join(cell.text_content().split())
            column = reach.stop
    columns = range(1 + max((across for _, across in grid), default=-1))
    return [
        [grid.get((row_number, column), "") for column in columns]
        for row_number in range(1 + max((below for below, _ in grid), default=-1))
    ]


def tables(body: TableBody, page: ParsedPage, findings: PdfFindings) -> list[Block]:
    text = tabled(
        [
            row
            for line in body.lines
            for span in line.spans
            if span.html
            for row in grid_rows(span.html)
        ]
    )
    where = turned_back(area(page, body.bbox), findings)
    return [Table(text=text, places=[placed(where, 0, len(text))])] if text else []


def listings(body: CodeBody, page: ParsedPage, findings: PdfFindings) -> list[Block]:
    # The engine's language model reads a listing whole, however the file is read: it comes
    # as one line that keeps its line breaks, and no line is detected in it. So the box of a
    # line is cut evenly into as many rows as the line holds. The last row ends where the
    # box itself ends, so that no row lies a hair past the edge of the page.
    lines = [(line, code) for line in body.lines if (code := line_code(line)).strip()]
    places: list[Place] = []
    offset = 0
    for line, code in lines:
        whole = area(page, line.bbox)
        rows = code.split(LINE_BREAK)
        cuts = [whole.top + whole.height * number / len(rows) for number in range(len(rows))]
        tops = [*cuts, whole.top + whole.height]
        for row, (top, bottom) in zip(rows, pairwise(tops), strict=True):
            where = whole.model_copy(update={"top": top, "height": bottom - top})
            if row.strip():
                places.append(placed(turned_back(where, findings), offset, offset + len(row)))
            offset += len(row) + len(LINE_BREAK)
    return [Code(text=LINE_BREAK.join(code for _, code in lines), places=places)] if lines else []


def member_blocks(member: Member, page: ParsedPage, findings: PdfFindings) -> list[Block]:
    # A picture or a chart is a figure without words or places: what describes it is its
    # captions and notes, which are paragraphs of their own, and its picture is drawn apart.
    match member:
        case OwnParagraph():
            return paragraphs(shown_lines(page, member.lines, findings), findings)
        case TableBody():
            return tables(member, page, findings)
        case CodeBody():
            return listings(member, page, findings)
        case PictureBody():
            return [Figure(source="", text="")]


def text_chains(
    pages: list[ParsedPage], findings: PdfFindings
) -> dict[tuple[int, int], list[ShownLine]]:
    # Every text that starts a paragraph, with its own lines and those of the texts that go
    # on from it, each line on the page where it was found.
    chains: dict[tuple[int, int], list[ShownLine]] = {}
    starts: list[tuple[int, int]] = []
    for page in pages:
        continued = page.continued()
        for region in page.preproc_blocks:
            if isinstance(region, Text):
                if region.index not in continued:
                    starts.append((page.page_idx, region.index))
                lines = shown_lines(page, region.lines, findings)
                chains.setdefault(starts[-1], []).extend(lines)
    return chains


def detected_lines(parsed: ParsedPages) -> dict[PageNumber, list[Area]]:
    # The boxes of the lines detected on each page apart from the words. A line without width
    # or height shows no word, and takes no share of any.
    match parsed:
        case PicturePages(pages=pages, line_boxes=boxes):
            return {
                page.page_idx: [
                    line_box
                    for box in boxes[page.page_idx]
                    if (line_box := area(page, box)).width and line_box.height
                ]
                for page in pages
            }
        case _:
            return {page.page_idx: [] for page in parsed.pages}


def other_boxes(page: ParsedPage, body: PictureBody) -> list[Box]:
    # The boxes of a page but a picture's own: those of the regions read and of those set
    # aside, as headers and footers, and of the members of every group. A group's own box is
    # the box of its picture, chart, table or listing, which its members already give.
    members = [
        member
        for region in page.preproc_blocks
        if isinstance(region, Group)
        for member in region.blocks
    ]
    regions = [
        region
        for region in [*page.preproc_blocks, *page.discarded_blocks]
        if not isinstance(region, Group)
    ]
    return [found.bbox for found in [*regions, *members] if found is not body]


def rooms_along(
    start: float, end: float, other_start: float, other_end: float, apart: float
) -> tuple[float, float]:
    # The room another box leaves a picture's box before its start and after its end along
    # one axis of the page, the two lying so far apart along the other axis, less than
    # nothing where they overlap along it. A box wholly beyond an end, within the margin's
    # reach along the other axis, leaves half the gap between them. A box that overlaps the
    # picture's leaves no room past an end it reaches past, and one inside it leaves the
    # whole margin.
    apart_along = max(other_start - end, start - other_end)
    overlapping = apart_along < 0 and apart < 0
    if overlapping:
        return (
            0.0 if other_start < start else PICTURE_MARGIN,
            0.0 if other_end > end else PICTURE_MARGIN,
        )
    reached = apart < PICTURE_MARGIN
    before = (start - other_end) / 2 if reached and other_end <= start else PICTURE_MARGIN
    after = (other_start - end) / 2 if reached and other_start >= end else PICTURE_MARGIN
    return before, after


def widened(box: Box, others: list[Box]) -> Box:
    # A picture's box grown by the margin on each side, as far as the other boxes of its page
    # leave room. It may reach past the page, and area cuts it to the page.
    left, top, right, bottom = box
    to_left = to_top = to_right = to_bottom = PICTURE_MARGIN
    for other_left, other_top, other_right, other_bottom in others:
        apart_across = max(other_left - right, left - other_right)
        apart_down = max(other_top - bottom, top - other_bottom)
        before, after = rooms_along(left, right, other_left, other_right, apart_down)
        to_left, to_right = min(to_left, before), min(to_right, after)
        before, after = rooms_along(top, bottom, other_top, other_bottom, apart_across)
        to_top, to_bottom = min(to_top, before), min(to_bottom, after)
    return (left - to_left, top - to_top, right + to_right, bottom + to_bottom)


def pdf_blocks(parsed: ParsedPages, stored: StoredFile, turned: list[Quarters]) -> PdfReading:
    # The blocks of a file that the engine read without a turned page, with their places on
    # the pages as the PDF shows them: turned by so many quarters from the way they were read.
    # The members of a group come in the engine's order, a figure where its picture stands.
    from_pictures = isinstance(parsed, PicturePages)
    spellings = {
        page.page_idx: frozenset()
        if from_pictures
        else frozenset(LETTER_RUN.findall(stored.pages[page.page_idx].text.translate(LIGATURES)))
        for page in parsed.pages
    }
    findings = PdfFindings(
        whole_words=whole_words(parsed.pages, spellings),
        from_pictures=from_pictures,
        straight=frozenset(number for number, page in enumerate(stored.pages) if page.straight),
        turned=turned,
        spellings=spellings,
        proportions={page.page_idx: page.page_size[1] / page.page_size[0] for page in parsed.pages},
        line_boxes=detected_lines(parsed),
    )
    chains = text_chains(parsed.pages, findings)
    blocks: list[Block] = []
    figures: dict[BlockNumber, Area] = {}
    for page in parsed.pages:
        continued = page.continued()
        for region in page.preproc_blocks:
            match region:
                case Text() if region.index not in continued:
                    lines = chains[page.page_idx, region.index]
                    blocks.extend(items_or_paragraphs(lines, findings, blocks))
                case Title():
                    blocks.extend(headings(region, page, findings))
                case OwnParagraph(type=RegionType.DISPLAY_FORMULA):
                    blocks.extend(formulas(shown_lines(page, region.lines, findings), findings))
                case OwnParagraph():
                    blocks.extend(paragraphs(shown_lines(page, region.lines, findings), findings))
                case Group():
                    for member in region.blocks:
                        if isinstance(member, PictureBody):
                            others = other_boxes(page, member)
                            cut = widened(member.bbox, others)
                            figures[len(blocks)] = turned_back(area(page, cut), findings)
                        blocks.extend(member_blocks(member, page, findings))
        # A footnote says something the document says, so it is kept: as a paragraph after
        # the text of its page, where it interrupts no sentence of that page. The engine does
        # not always list the notes of a page in the order they stand, so they go top down.
        notes = [margin for margin in page.discarded_blocks if isinstance(margin, OwnParagraph)]
        for note in sorted(notes, key=lambda note: area(page, note.bbox).top):
            blocks.extend(paragraphs(shown_lines(page, note.lines, findings), findings))
    return PdfReading(blocks=blocks, figures=figures)


def names_document(title: str) -> bool:
    # A program that cannot write a title's characters writes question marks in their place,
    # so a title names the document when most of what it shows is letters and digits, and it
    # is not the name of a file.
    characters = "".join(title.split())
    letters_and_digits = sum(character.isalnum() for character in characters)
    return 2 * letters_and_digits > len(characters) and not title.lower().endswith(FILE_SUFFIXES)


def document_title(own: str, blocks: list[Block], name: str) -> str:
    top_first = sorted(
        (block for block in blocks if isinstance(block, Heading)),
        key=lambda heading: heading.level,
    )
    if names_document(own):
        return own
    if top_first:
        return top_first[0].text
    return name


def webp_of(drawing: Image.Image) -> bytes:
    encoded = io.BytesIO()
    drawing.save(encoded, PICTURE_FORMAT, quality=PICTURE_QUALITY)
    return encoded.getvalue()


def drawing_scale(width: float, height: float) -> float:
    # The pixels a point that a region so many points wide and high is drawn at: two, or fewer
    # where its longer side would come out longer than WebP holds, or where it would come out
    # with more pixels than Pillow opens without taking it for a decompression bomb, the bound
    # that a web page's picture is kept within as well. A region of no width or height comes
    # out as nothing at any scale.
    if not width or not height:
        return PICTURE_SCALE
    scales = [PICTURE_SCALE, (WEBP_LONGEST_SIDE + 1 - ROUNDED_SIDE) / max(width, height)]
    bound = Image.MAX_IMAGE_PIXELS
    if bound is not None:
        # The scale s at which (width * s + 2) * (height * s + 2) pixels make the bound.
        sides, area = ROUNDED_SIDE * (width + height), width * height
        reach = math.sqrt(sides**2 - 4 * area * (ROUNDED_SIDE**2 - bound))
        scales.append((reach - sides) / (2 * area))
    return min(scales)


def drawn_pictures(
    file: Path, figures: dict[BlockNumber, Area], folder: Path
) -> dict[BlockNumber, ExtractedPicture]:
    # The picture of each figure, by the number of its block: its region drawn alone, at the
    # scale drawing_scale gives, from its page as the file shows it. The page is open, and
    # PDFium held, while the region is drawn and no longer: the drawing is encoded and written
    # once the page is closed. A region that would come out as nothing, or small, is not
    # drawn, and one whose drawing or encoding fails is told of in the log; either way its
    # figure gets no picture.
    folder.mkdir(exist_ok=True)
    pictures: dict[BlockNumber, ExtractedPicture] = {}
    for number, where in figures.items():
        edges: PageEdges = (
            where.left,
            where.top,
            where.left + where.width,
            where.top + where.height,
        )
        with open_page(file, where.page) as page:
            scale = drawing_scale(where.width * page.width, where.height * page.height)
            left, top, right, bottom = page.pixels(edges, scale)
            sides = (page.width, page.height, page.width, page.height)
            points = tuple(round(edge * side, 1) for edge, side in zip(edges, sides, strict=True))
            if right - left < 1 or bottom - top < 1 or is_small_picture(right - left, bottom - top):
                continue
            try:
                drawing = page.drawn(edges, scale)
            except DRAWING_FAILURES as failure:
                logger.warning(UNDRAWN, where.page + 1, points, error_text(failure))
                continue
        try:
            encoded = webp_of(drawing)
        except ENCODING_FAILURES as failure:
            logger.warning(UNDRAWN, where.page + 1, points, error_text(failure))
            continue
        picture = folder / f"{number}{PICTURE_SUFFIX}"
        picture.write_bytes(encoded)
        pictures[number] = ExtractedPicture(
            block=number,
            file=picture,
            media_type=PICTURE_MEDIA_TYPE,
            width=drawing.width,
            height=drawing.height,
        )
    return pictures


def without_unpictured_figures(
    read: PdfReading, pictures: dict[BlockNumber, ExtractedPicture], languages: str | None = None
) -> tuple[list[Block], list[ExtractedPicture]]:
    # The blocks read without the figures that got no picture, and the pictures numbered by
    # the blocks kept. A figure without a picture would hold nothing at all, no words, no place
    # and no picture: its region was small, an icon or a mark, or its drawing failed.
    blocks: list[Block] = []
    kept: list[ExtractedPicture] = []
    program = shutil.which("tesseract") if languages else None
    deadline = time.monotonic() + figure_text.DOCUMENT_SECONDS
    for number, block in enumerate(read.blocks):
        if number in read.figures:
            if number not in pictures:
                continue
            kept.append(pictures[number].model_copy(update={"block": len(blocks)}))
        blocks.append(block)
        remaining = deadline - time.monotonic()
        if number in pictures and program and languages and remaining > 0:
            blocks.extend(
                figure_text.read_labels(
                    Path(program),
                    languages,
                    pictures[number],
                    read.figures[number],
                    remaining,
                )
            )
    if kept and not any(block.text for block in blocks):
        # A picture can lead back to the original even when no words were recognised.
        # Mark its box with an empty text range so there is nothing to quote or translate.
        for number, picture in zip(sorted(pictures), kept, strict=True):
            blocks[picture.block].places = [placed(read.figures[number], 0, 0)]
    return blocks, kept


class NoReadablePdfText(UnreadableSource):
    """The engine completed a reading with no usable text or pictures."""


def read_window(
    file: Path, engine: Path, folder: Path, report_window: ReportWindow | None
) -> PdfReading:
    upright = upright_file(file, folder / UPRIGHT_COPY)
    measured = measured_file(upright.file, folder / MEASURED_COPY)
    handed = plain_letters_file(measured, folder / PLAIN_COPY)
    stored = stored_file(handed)
    to_parse = FileToParse(file=handed, engine=engine, folder=folder)
    parsed = parsed_pages(to_parse, len(stored.pages), report_window)
    if [page.page_idx for page in parsed.pages] != list(range(len(stored.pages))):
        raise UnparsedFile("the PDF engine returned missing or out-of-order pages")
    return pdf_blocks(parsed, stored, upright.turned)


def visible_pages(file: Path, first: int, stop: int, copy: Path) -> None:
    # Repaint through MuPDF's PDF device. This resolves the default view, including
    # layers inside forms, and keeps visible text and paths as PDF objects. Copying
    # the layer settings alone would let a text extractor read hidden words.
    import pymupdf

    with MUPDF_IN_USE, pymupdf.open(file) as document:  # type: ignore[no-untyped-call]
        document.select(range(first, stop))
        copy.write_bytes(document.convert_to_pdf())


def read_windows(
    file: Path, count: int, engine: Path, folder: Path, report_window: ReportWindow | None
) -> PdfReading:
    blocks: list[Block] = []
    figures: dict[BlockNumber, Area] = {}
    with pikepdf.open(file) as original:
        layered = "/OCProperties" in original.Root
        if not layered and count <= PAGES_PER_WINDOW:
            return read_window(file, engine, folder, report_window)
        for first in range(0, count, PAGES_PER_WINDOW):
            with TemporaryDirectory(dir=folder) as workspace:
                part = Path(workspace)
                source = part / "pages.pdf"
                stop = min(count, first + PAGES_PER_WINDOW)
                if layered:
                    visible_pages(file, first, stop, source)
                else:
                    with pikepdf.Pdf.new() as window:
                        window.pages.extend(original.pages[first:stop])
                        window.save(source)
                reading = read_window(source, engine, part, report_window)
                for number, area_found in reading.figures.items():
                    area_found.page += first
                    figures[len(blocks) + number] = area_found
                for block in reading.blocks:
                    for place in block.places:
                        if isinstance(place, PagePlace):
                            place.page += first
                    if isinstance(block, ListItem) and not block.ordered:
                        block.position = bullet_position(blocks)
                    blocks.append(block)
    return PdfReading(blocks=blocks, figures=figures)


def extract_pdf(
    file: Path,
    name: str,
    engine: Path,
    folder: Path,
    figure_languages: str | None = None,
    *,
    report_window: ReportWindow | None = None,
) -> Extracted:
    # The name is what the file goes by where it has no title of its own; the folder is
    # where the engine may write, and is the caller's to clear. The engine is given the file
    # with no page turned, with fonts that say how far their letters reach, and with plain
    # letters for those of the mathematical alphabets; the text layer is read from that file,
    # so that its words are the engine's. What the engine finds is placed on the pages as the
    # file shows them, and the pictures of its figures are drawn from the file itself. Labels
    # read from figures count as readable text even on a page made entirely of pictures.
    count, title = file_extent(file)
    read = read_windows(file, count, engine, folder, report_window)
    pictures = drawn_pictures(file, read.figures, folder / PICTURES_FOLDER)
    blocks, kept = without_unpictured_figures(read, pictures, figure_languages)
    if not kept and not any(block.text for block in blocks):
        raise NoReadablePdfText(f"no readable text or pictures in {name}")
    return Extracted(title=document_title(title, blocks, name), blocks=blocks, pictures=kept)
