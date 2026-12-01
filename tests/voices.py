from collections.abc import Sequence
from enum import StrEnum
from itertools import pairwise

from hypothesis import strategies as st
from pydantic import BaseModel

from infonium.document import SpeakerId
from infonium.speakers.attribution import with_speakers
from infonium.speakers.turns import SpeakerTurn, VoiceTurn
from infonium.transcript import Transcript, Utterance

# Who speaks when in a recording and what is said, as the judgments of its speakers make it up.

# Times are drawn in sixteenths of a second, which floats hold and add up exactly, so that a
# recording meets a limit told in seconds, or misses it, by one of them.
TICKS = 16
HALF_SECOND = TICKS // 2
TWO_SECONDS = 2 * TICKS
THIRTY_SECONDS = 30 * TICKS
VOICES = tuple(f"speaker_{number}" for number in range(8))
# What holds the floor where nobody does.
UNHELD = "nobody at all"


# How long nobody speaks between two turns, in ticks: not at all, for a moment, or for minutes.
silences = st.one_of(st.integers(0, 24), st.integers(25, 2000))


def voice_turn(voice: SpeakerId, start: int, end: int) -> VoiceTurn:
    # A turn from one tick of a recording to another.
    return VoiceTurn(speaker=voice, start=start / TICKS, end=end / TICKS)


def speaker_turn(speaker: SpeakerId | None, start: int, end: int) -> SpeakerTurn:
    return SpeakerTurn(speaker=speaker, start=start / TICKS, end=end / TICKS)


def utterance(text: str, start: int, end: int) -> Utterance:
    return Utterance(text=text, moment=start / TICKS, duration=(end - start) / TICKS)


def holders(
    turns: Sequence[VoiceTurn] | Sequence[SpeakerTurn], start: float, end: float
) -> set[SpeakerId | None]:
    # Whose the turns, of which no two overlap, are between two moments: everyone's who has one
    # there, and UNHELD where there is none for a while.
    inside = {moment for turn in turns for moment in (turn.start, turn.end) if start < moment < end}
    return {
        next((turn.speaker for turn in turns if turn.start <= before and after <= turn.end), UNHELD)
        for before, after in pairwise(sorted({start, end, *inside}))
    }


@st.composite
def reports(draw: st.DrawFn) -> list[VoiceTurn]:
    # Turns as an engine may report them, in any order and overlapping as they may, of one to
    # eight voices; on a grid of a tick to a second and a half, so that turns often touch, begin
    # together, end together or are the same.
    grid = draw(st.sampled_from((1, 2, HALF_SECOND, 24)))
    voices = st.sampled_from(VOICES[: draw(st.integers(1, len(VOICES)))])
    spans = draw(st.lists(st.tuples(voices, st.integers(0, 40), st.integers(1, 12)), max_size=20))
    return [voice_turn(voice, start * grid, (start + long) * grid) for voice, start, long in spans]


@st.composite
def successions(draw: st.DrawFn) -> list[VoiceTurn]:
    # Voices that speak one after another, each beside others than itself, with silences between
    # them or none: for half a second or more where the voices before and after are the same, and
    # for a tick or more otherwise.
    voices = [draw(st.sampled_from(VOICES[:4]))]
    for step in draw(st.lists(st.integers(1, 3), max_size=12)):
        voices.append(VOICES[(VOICES.index(voices[-1]) + step) % 4])
    turns: list[VoiceTurn] = []
    at = 0
    for number, voice in enumerate(voices):
        between_one = 0 < number < len(voices) - 1 and voices[number - 1] == voices[number + 1]
        start = at + draw(silences)
        at = start + draw(st.integers(HALF_SECOND if between_one else 1, 40))
        turns.append(voice_turn(voice, start, at))
    return turns


class Interrupted(BaseModel):
    # A report of voices that take turns, and the interruptions in it, each with the voice that
    # speaks before it and after it.
    report: list[VoiceTurn]
    interruptions: list[tuple[VoiceTurn, SpeakerId]]


@st.composite
def interrupted(draw: st.DrawFn) -> Interrupted:
    # Voices that take turns, each of which speaks for half a second or more, and is interrupted one
    # to three times by any other for less than that, and then speaks on for a second or more; an
    # interruption may begin while the voice it interrupts still speaks, and that one may go on
    # before it ends, but no two interruptions meet.
    report: list[VoiceTurn] = []
    interruptions: list[tuple[VoiceTurn, SpeakerId]] = []
    at = 0
    for voice in draw(st.lists(st.sampled_from(VOICES[:4]), min_size=1, max_size=3, unique=True)):
        begins = at + draw(silences)
        at = begins + draw(st.integers(HALF_SECOND, 40))
        report.append(voice_turn(voice, begins, at))
        for _ in range(draw(st.integers(1, 3))):
            begins = at + draw(st.one_of(st.integers(1 - HALF_SECOND, 0), silences))
            ends = begins + draw(st.integers(1, HALF_SECOND - 1))
            other = draw(st.sampled_from([other for other in VOICES[:4] if other != voice]))
            interruptions.append((voice_turn(other, begins, ends), voice))
            goes_on = max(at, ends + draw(st.one_of(st.integers(1 - HALF_SECOND, 0), silences)))
            at = goes_on + 2 * HALF_SECOND + draw(st.integers(0, 40))
            report.append(voice_turn(voice, goes_on, at))
    report += [turn for turn, _ in interruptions]
    return Interrupted(report=draw(st.permutations(report)), interruptions=interruptions)


class Cast(BaseModel):
    # Who holds the floor of a recording one after another, its speakers, and the runs in which
    # only voices that are no speaker's hold it.
    floor: list[VoiceTurn]
    speakers: list[SpeakerId]
    runs: list[list[VoiceTurn]]


@st.composite
def casts(draw: st.DrawFn) -> Cast:
    # Two or three speakers, one of whom holds the floor for five minutes or more, and the others
    # for 30 seconds or more; and up to five other voices, each of which holds it for less than 30
    # seconds and than a tenth of the time. The speakers take one to three turns each, with a run
    # of up to two turns of other voices, of half a second to two and a half seconds, before each
    # and after the last.
    voices = draw(st.permutations(VOICES))
    speakers = voices[: draw(st.integers(2, 3))]
    others = st.tuples(st.sampled_from(voices[3:]), st.integers(HALF_SECOND, 39))
    extra = draw(st.lists(st.sampled_from(speakers), max_size=2))
    turning = [
        (speakers[0], 10 * THIRTY_SECONDS),
        *((speaker, THIRTY_SECONDS) for speaker in speakers[1:]),
        *((speaker, HALF_SECOND) for speaker in extra),
    ]
    floor: list[VoiceTurn] = []
    runs: list[list[VoiceTurn]] = []
    at = 0
    for spoken in [*turning, None]:
        at += draw(st.integers(0, 24))
        runs.append([])
        for voice, ticks in draw(st.lists(others, max_size=2)):
            runs[-1].append(voice_turn(voice, at, at + ticks))
            at += ticks + draw(st.integers(0, 4))
        floor += runs[-1]
        if spoken is not None:
            speaker, least = spoken
            start = at + draw(st.integers(0, 24))
            at = start + least + draw(st.integers(0, THIRTY_SECONDS))
            floor.append(voice_turn(speaker, start, at))
    return Cast(floor=floor, speakers=speakers, runs=[run for run in runs if run])


# What is said: texts whose places to cut them at are known.


class Place(StrEnum):
    # Where a text may be cut between two speakers, the best first.
    SENTENCE = "after the end of a sentence"
    CLAUSE = "after the end of a clause"
    WORDS = "between two words"


class Script(StrEnum):
    # What stands between two words: a space, or nothing between two Chinese characters.
    SPACED = " "
    UNSPACED = ""


MARKS = {
    Script.SPACED: {
        Place.SENTENCE: (".", "?", "!", "\N{HORIZONTAL ELLIPSIS}", "?!", '."', ".)"),
        Place.CLAUSE: (",", ";", ":"),
        Place.WORDS: ("",),
    },
    Script.UNSPACED: {
        Place.SENTENCE: (
            "\N{IDEOGRAPHIC FULL STOP}",
            "\N{FULLWIDTH QUESTION MARK}",
            "\N{FULLWIDTH EXCLAMATION MARK}",
            "\N{IDEOGRAPHIC FULL STOP}\N{RIGHT DOUBLE QUOTATION MARK}",
        ),
        Place.CLAUSE: ("\N{FULLWIDTH COMMA}", "\N{FULLWIDTH SEMICOLON}", "\N{FULLWIDTH COLON}"),
        Place.WORDS: ("",),
    },
}
scripts = st.sampled_from(Script)
HAN = "天地人日月水火山石田土木禾米竹雨云风雪春夏秋冬江河湖海"


class Word(BaseModel):
    # A word, a number or a Chinese character, the mark that follows it, and the place after it.
    text: str
    mark: str = ""
    after: Place = Place.WORDS


class Written(BaseModel):
    # A text, where its words and numbers stand in it, and the places at which a word begins after
    # another.
    text: str
    words: list[tuple[int, int]]
    places: dict[Place, list[int]]


def written(words: Sequence[Word], script: Script) -> Written:
    text = ""
    stands: list[tuple[int, int]] = []
    places: dict[Place, list[int]] = {place: [] for place in Place}
    for word, following in zip(words, [*words[1:], None], strict=True):
        if any(character.isalnum() for character in word.text):
            stands.append((len(text), len(text) + len(word.text)))
        text += word.text + word.mark
        if following is not None:
            text += script.value
            places[word.after].append(len(text))
    return Written(text=text, words=stands, places=places)


def short_words(script: Script) -> st.SearchStrategy[str]:
    # Words of one to four letters, or Chinese characters.
    letters = st.sampled_from("abcdefghijklmnopqrstuvwxyz")
    characters = st.sampled_from(HAN)
    return characters if script is Script.UNSPACED else st.text(letters, min_size=1, max_size=4)


@st.composite
def marked(draw: st.DrawFn, script: Script, word: st.SearchStrategy[str], *places: Place) -> Word:
    # A word followed by the mark of one of the kinds of place given.
    place = draw(st.sampled_from(places))
    return Word(text=draw(word), mark=draw(st.sampled_from(MARKS[script][place])), after=place)


# Words and numbers that hold marks, or the letters of another script than the one around them, and
# marks that stand alone.
words_alone = st.one_of(
    st.sampled_from(
        ["3.7", "10:30", "1,000,000", "example.com", "don't", "e-mail", "U.S.", "3.7%"]
    ),
    st.from_regex(r"[0-9]{1,4}(?:[.,:][0-9]{1,3}){0,3}", fullmatch=True),
    st.from_regex(r"[a-z]{1,8}(?:\.[a-z]{2,4}){1,2}", fullmatch=True),
    st.from_regex(r"[A-Za-z]{2,8}(?:-?[0-9]{1,2})?", fullmatch=True),
    st.sampled_from(["naïve", "Ødegård", "Москва", "한국어", "Αθήνα"]),
)
marks_alone = st.sampled_from(["\N{EM DASH}", "...", "?!", "-", "(", "\N{EIGHTH NOTE}", "🙂"])


@st.composite
def texts(draw: st.DrawFn) -> Written:
    # Texts of up to fourteen words or numbers of every kind and marks, at least one a word, in a
    # script with spaces or in Chinese, where words of another script stand among the characters.
    script = draw(st.sampled_from(Script))
    kinds = [words_alone, short_words(script), short_words(script)]
    if script is Script.SPACED:
        kinds[1] = marks_alone
    words = draw(st.lists(marked(script, st.one_of(kinds), Place.WORDS, *Place), max_size=13))
    words.insert(
        draw(st.integers(0, len(words))), draw(marked(script, short_words(script), Place.WORDS))
    )
    apart = [words[0]]
    for word in words[1:]:
        # Two words of another script are one word, unless a character stands between them.
        if script is Script.UNSPACED and not {*apart[-1].text, *word.text} & {*HAN}:
            apart.append(Word(text=HAN[0]))
        apart.append(word)
    return written(apart, script)


# How long between two turns no turn is, in ticks: not at all, or for five seconds at most.
gaps_between = st.one_of(st.just(0), st.integers(0, 5 * TICKS))


@st.composite
def speaker_turns(
    draw: st.DrawFn, gaps: st.SearchStrategy[int] = gaps_between
) -> list[SpeakerTurn]:
    # Turns of a tick to half a minute, in order, of speakers or of nobody, each beside others than
    # its own, with gaps between them as drawn.
    turns: list[SpeakerTurn] = []
    at = draw(gaps)
    for speaker, ticks in draw(
        st.lists(
            st.tuples(
                st.sampled_from([None, *VOICES[:3]]),
                st.one_of(st.integers(1, 16), st.integers(16, THIRTY_SECONDS)),
            ),
            max_size=12,
        )
    ):
        if not turns or turns[-1].speaker != speaker:
            turns.append(speaker_turn(speaker, at, at + ticks))
            at += ticks + draw(gaps)
    return turns


@st.composite
def transcripts(draw: st.DrawFn) -> tuple[Transcript, list[Written]]:
    # One to six utterances of up to ten seconds, in the order they are spoken, which overlap as
    # captions may or lie apart, and what each says.
    utterances: list[Utterance] = []
    said = draw(st.lists(texts(), min_size=1, max_size=6))
    at = 0
    for text in said:
        at += draw(st.integers(0, 8 * TICKS))
        utterances.append(utterance(text.text, at, at + draw(st.integers(0, 10 * TICKS))))
    return Transcript(utterances=utterances), said


# How long each character of an utterance takes, in ticks, unless a test draws another time.
paces = st.integers(1, 3)


class Shared(BaseModel):
    # An utterance that speakers share, the one of its number in a transcript, as long for each
    # character of its text as for another: the turns of the recording, those of them that share
    # it, and the places in its text at which the floor passes from one of these to the next.
    said: Written
    transcript: Transcript
    number: int
    turns: list[SpeakerTurn]
    sharing: list[SpeakerTurn]
    changes: list[int]


@st.composite
def shared(
    draw: st.DrawFn,
    said: Written,
    changes: list[int],
    silence: int = 0,
    paces: st.SearchStrategy[int] = paces,
) -> Shared:
    # Two speakers take turns, with so many ticks of silence between them. The first has had the
    # floor for up to ten seconds when the utterance begins, and the last keeps it for up to ten
    # seconds more. A turn of another speaker, or of nobody, may come before theirs and after. The
    # utterance lasts for so many ticks for each of its characters. An utterance may begin before
    # it, and one after it, but none before the floor has passed for the last time.
    pace = draw(paces)
    one, other, third = draw(st.permutations(VOICES))[:3]
    earlier = draw(st.integers(1, 20 * TICKS))
    begins = earlier + draw(st.integers(0, 10 * TICKS))
    ends = begins + pace * len(said.text)
    later = ends + draw(st.integers(0, 10 * TICKS))
    passing = [begins + pace * change for change in changes]
    sharing = [
        speaker_turn([one, other][number % 2], start, end - silence)
        for number, (start, end) in enumerate(pairwise([earlier, *passing, later + silence]))
    ]
    around = [
        speaker_turn(draw(st.sampled_from([third, None])), start, end)
        for start, end in ((0, earlier), (later, later + 5 * TICKS))
    ]
    at_first, at_last = draw(st.booleans()), draw(st.booleans())
    before, after = draw(st.booleans()), draw(st.booleans())
    starts = [draw(st.integers(0, begins)), draw(st.integers(passing[-1], ends + 5 * TICKS))]
    beside = [
        utterance(text, start, start + draw(st.integers(0, 5 * TICKS)))
        for text, start in zip(("Before that.", "After that."), starts, strict=True)
    ]
    return Shared(
        said=said,
        transcript=Transcript(
            utterances=[
                *beside[:before],
                utterance(said.text, begins, ends),
                *beside[1 : 1 + after],
            ]
        ),
        number=int(before),
        turns=[*around[:at_first], *sharing, *around[1 : 1 + at_last]],
        sharing=sharing,
        changes=changes,
    )


# What becomes of it: pieces of utterances, as they are given to speakers.


class Cut(BaseModel):
    # An utterance, and the pieces it became, each with where it begins in the utterance's text.
    whole: Utterance
    pieces: list[Utterance]
    begins: list[int]


def cuts(transcript: Transcript, turns: list[SpeakerTurn]) -> list[Cut]:
    # What each utterance in turn became: pieces that follow one another in its text with nothing
    # but white space between them.
    pieces = with_speakers(transcript, turns).utterances[::-1]
    found: list[Cut] = []
    for whole in transcript.utterances:
        found.append(Cut(whole=whole, pieces=[], begins=[]))
        at = 0
        while left := whole.text[at:].strip():
            at = len(whole.text) - len(left)
            assert pieces and whole.text.startswith(pieces[-1].text, at), (
                f"A1: the words {left!r} of an utterance do not stay in their order, but there "
                f"are {[piece.text for piece in reversed(pieces)]}"
            )
            found[-1].begins.append(at)
            found[-1].pieces.append(pieces.pop())
            at += len(found[-1].pieces[-1].text)
    assert not pieces, f"A1: words are added to a transcript: {[piece.text for piece in pieces]}"
    return found


def cut_of(spoken: Shared) -> Cut:
    return cuts(spoken.transcript, spoken.turns)[spoken.number]
