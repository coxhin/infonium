import re
from collections import Counter
from collections.abc import Callable, Iterator
from itertools import groupby, permutations

from pydantic import BaseModel

from infonium.document import WORD_GAP, SpeakerId, SpeakerName, is_unspaced
from infonium.speakers.spoken import Said

# What a name is called by besides the whole of it: each of its words, but those that are no
# one's own, and a Chinese name of three characters without the first of them, which is the
# family's.
LEAST_ALIAS_LETTERS = 3
NOBODYS_OWN = re.compile(
    r"dr|mr|mrs|ms|miss|prof|professor|doctor|sir|dame|lord|lady|judge|president|senator|mayor"
    r"|minister|captain|father|sister|brother|rev|von|van|der|den|del",
    re.IGNORECASE,
)
CHINESE_NAME_CHARACTERS = 3
# What captions put in brackets, as "(Ann chuckles)", is not said.
BRACKETED = re.compile(
    r"\s*(?:(?:\([^()]*\)|\[[^\[\]]*\]|"
    r"\N{FULLWIDTH LEFT PARENTHESIS}[^\N{FULLWIDTH LEFT PARENTHESIS}"
    r"\N{FULLWIDTH RIGHT PARENTHESIS}]*\N{FULLWIDTH RIGHT PARENTHESIS})\s*)+"
)
APOSTROPHE = "['\N{RIGHT SINGLE QUOTATION MARK}]"
# How speakers give their own names: what comes before the name, with what they are in between,
# as in "I'm your host, Ann Lee" and "I'm NPR's Ann Lee", or a greeting, as in "Hey, it's Ann Lee".
GREETING = r"(?i:hello|hi|hey|good (?:morning|afternoon|evening))(?: \w+){0,2}"
ROLE = (
    r"(?:(?:your|the|an?|also) )?(?:[\w'\N{RIGHT SINGLE QUOTATION MARK}-]+ ){0,3}"
    r"(?:co-?)?(?:host|anchor|reporter|producer|editor|correspondent|presenter|moderator),? "
)
OWN_NAME_OPENS = (
    rf"(?:(?:\b(?:I am|I{APOSTROPHE}m|call me)|\b[Mm]y name(?: is|{APOSTROPHE}s)) "
    rf"(?:{ROLE}|[A-Z][\w.&-]*{APOSTROPHE}s )?"
    rf"|\b{GREETING}[,.!]? (?:it{APOSTROPHE}s|[Tt]his is) )"
)
OWN_NAME_FOLLOWS = re.compile(
    rf"{OWN_NAME_OPENS}$"
    r"|(?:我是|我叫|我的名字是|我的名字叫)"
    r"(?:(?:本期|今天的|你们的|节目的)?(?:主持人|主播|记者))?\s*$"
)
OWN_NAME_GIVEN = re.compile(rf"{OWN_NAME_OPENS}((?:\S+ ){{0,3}}\S+)")
WORD_ENDS = re.compile(r"\w{2,}[^\w\s]+$")
OWN_NAME_BEFORE = re.compile(r"^ (?:here|speaking)\b")
NAME_GOES_ON = re.compile(r" ([^\W\d_]\w+)")
# A name that owns what follows is that of another, whom it does not call: "I'm Ann Lee's
# producer".
OWNS = re.compile(rf"^(?:{APOSTROPHE}s\b|的)")
# Where a name tells nothing of who says it: where it may be given as one's own or as another's,
# and where it is part of a show's name.
MAY_BE_OWN = re.compile(rf"(?:\b[Tt]his is|\b[Ii]t{APOSTROPHE}s|这里是) ?$")
SHOW_FOLLOWS = re.compile(
    rf"^(?:{APOSTROPHE}s)? (?:[A-Z]\w+ ){{0,2}}"
    r"(?:Podcast|Show|Report|Hour|Experience|Program|Interview|Files|Pod|Project)\b"
)
SENTENCE_BEGINS = re.compile(
    r"(?:^|[.?!\N{HORIZONTAL ELLIPSIS}\N{IDEOGRAPHIC FULL STOP}\N{FULLWIDTH QUESTION MARK}"
    r"\N{FULLWIDTH EXCLAMATION MARK}][\"'\N{RIGHT DOUBLE QUOTATION MARK}]*)\s*"
    rf"(?:{GREETING},? )?$"
)
# How a person is called by name: set apart from what is said to them by a mark after it, and by
# a mark, a greeting or a word that takes up the talk before it.
CALLED_AFTER = re.compile(
    r"(?:^|[.?!,;:\N{EM DASH}\N{HORIZONTAL ELLIPSIS}\N{IDEOGRAPHIC FULL STOP}"
    r"\N{FULLWIDTH QUESTION MARK}\N{FULLWIDTH EXCLAMATION MARK}\N{FULLWIDTH COMMA}]\s*"
    r"|\b(?:and|so|but|well|yeah|yes|no|okay|ok|oh|hi|hey|hello|thanks|thank you|welcome|morning"
    r"|afternoon|evening|night|please|right|now|here|you|sorry|bye),? )$",
    re.IGNORECASE,
)
CALLED_BEFORE = re.compile(
    r"^\s*(?:[.?!,;:\N{EM DASH}\N{HORIZONTAL ELLIPSIS}\N{IDEOGRAPHIC FULL STOP}"
    r"\N{FULLWIDTH QUESTION MARK}\N{FULLWIDTH EXCLAMATION MARK}\N{FULLWIDTH COMMA}]|$)"
)
QUESTION_MARKS = ("?", "\N{FULLWIDTH QUESTION MARK}")
# How much before and after a name is looked at for the above; how near to the start of a turn a
# name calls who spoke before it, and to its end who speaks next; and how much who spoke before or
# speaks next says at least for it to tell anything, since the engine often takes a few words for
# another's. A character of a script written without spaces counts as three.
LOOKED_AT = 160
NEAR_START = 60
NEAR_END = 150
LEAST_SAID = 40
UNSPACED_WEIGHT = 3
OWN_NAME_WEIGHT = 3


class Person(BaseModel):
    # Whom a model says a speaker is: the name they are to go by, and the name the model gives,
    # which is as it is said, and which a recogniser may have spelled otherwise.
    name: SpeakerName
    said: SpeakerName


class Mention(BaseModel):
    # A name where it is said, with so much of its turn before and after it as is looked at.
    name: SpeakerName
    before: str
    after: str


class Testimony(BaseModel):
    # What the turns of a recording tell of who its speakers are: for a speaker and a name, how
    # often they give the name as their own or are called by it, and how often they say it of
    # someone else. That someone speaks next after a name is said tells nothing: in 15 recordings
    # it bore out 2 more names that were right, and nearly twice as many of people who are only
    # talked about.
    answered: Counter[tuple[SpeakerId, SpeakerName]]
    said: Counter[tuple[SpeakerId, SpeakerName]]

    def weight(self, speaker: SpeakerId, name: SpeakerName) -> int:
        key = (speaker, name)
        return self.answered[key] - self.said[key]


def in_one_word(before: str, after: str) -> bool:
    # Whether two characters that stand side by side are parts of one word, which characters of a
    # script written without spaces are not.
    return all(character.isalnum() and not is_unspaced(character) for character in (before, after))


def places_of(words: list[str], text: str) -> Iterator[tuple[int, int]]:
    # Where a text holds one of the words given, the longest that stands there, as a whole word.
    longest_first = sorted(words, key=lambda word: (-len(word), word))
    for found in re.finditer("|".join(map(re.escape, longest_first)), text):
        start, end = found.span()
        begins = start == 0 or not in_one_word(text[start - 1], text[start])
        ends = end == len(text) or not in_one_word(text[end - 1], text[end])
        if begins and ends:
            yield start, end


def own_words(name: SpeakerName) -> set[str]:
    # What a person of this name is called by, in short.
    words = name.split()
    if len(words) > 1:
        return {
            word
            for word in (part.strip(".,") for part in words)
            if len(word) >= LEAST_ALIAS_LETTERS
            and word[0].isupper()
            and not NOBODYS_OWN.fullmatch(word)
        }
    if len(name) == CHINESE_NAME_CHARACTERS and all(map(is_unspaced, name)):
        return {name[1:]}
    return set()


def called_by(people: list[Person]) -> dict[SpeakerName, list[str]]:
    # What each of several people is called by: the name they are to go by, and besides, whole as
    # it is said or in short, what none of the others is called by.
    called = {
        person.name: {person.name, person.said, *own_words(person.name), *own_words(person.said)}
        for person in people
    }
    callers = Counter(word for words in called.values() for word in words)
    return {
        name: [name, *(word for word in sorted(words - {name}) if callers[word] == 1)]
        for name, words in called.items()
    }


def closed(bracketed: re.Match[str]) -> str:
    # What stands between the words on either side of what is put in brackets: nothing between
    # characters of a script written without spaces.
    text = bracketed.string
    beside = text[: bracketed.start()][-1:] + text[bracketed.end() :][:1]
    return "" if all(map(is_unspaced, beside)) else WORD_GAP


def unbracketed(turns: list[Said]) -> list[Said]:
    # The turns without what captions put in brackets; one that says nothing else is none.
    spoken = [
        turn.model_copy(update={"said": BRACKETED.sub(closed, turn.said).strip()}) for turn in turns
    ]
    heard = [turn for turn in spoken if any(map(str.isalnum, turn.said))]
    return [
        Said(speaker=speaker, said=WORD_GAP.join(turn.said for turn in run))
        for speaker, run in groupby(heard, key=lambda turn: turn.speaker)
    ]


def is_anothers(word: str, after: str, words: list[str]) -> bool:
    # Whether a word that a person is called by begins the name of somebody else, as the first
    # name of Chris Evans does in "Chris Wallace".
    following = NAME_GOES_ON.match(after)
    if following is None or WORD_GAP in word:
        return False
    return following[1][0].isupper() and following[1] not in words


def mentions(text: str, names: dict[SpeakerName, list[str]]) -> list[Mention]:
    return [
        Mention(
            name=name,
            before=text[max(0, start - LOOKED_AT) : start],
            after=text[end : end + LOOKED_AT],
        )
        for name, words in names.items()
        for start, end in places_of(words, text)
        if not is_anothers(text[start:end], text[end : end + LOOKED_AT], words)
    ]


def reach(text: str) -> int:
    return sum(UNSPACED_WEIGHT if is_unspaced(character) else 1 for character in text)


def is_own(mention: Mention) -> bool:
    given = OWN_NAME_FOLLOWS.search(mention.before) or (
        SENTENCE_BEGINS.search(mention.before) and OWN_NAME_BEFORE.match(mention.after)
    )
    return bool(given) and not OWNS.match(mention.after)


def tells_nothing(mention: Mention) -> bool:
    return bool(MAY_BE_OWN.search(mention.before) or SHOW_FOLLOWS.match(mention.after))


def calls(mention: Mention) -> bool:
    return bool(CALLED_AFTER.search(mention.before) and CALLED_BEFORE.match(mention.after))


def is_near(mention: Mention, turn: Said) -> tuple[bool, bool]:
    # Whether a name stands near the start of its turn, and near its end. One by which a short
    # turn calls someone is near its end where the turn asks, and near its start where the turn
    # goes on after it.
    start, end = reach(mention.before) <= NEAR_START, reach(mention.after) <= NEAR_END
    if start and end and calls(mention):
        if turn.said.endswith(QUESTION_MARKS):
            return False, True
        if any(map(str.isalnum, mention.after)):
            return True, False
    return start, end


def testimony(turns: list[Said], people: list[Person]) -> Testimony:
    # What the turns tell of who bears which name. Who is called by a name near the end of a turn
    # that says no other there speaks next, and who is called by one near its start spoke before,
    # but for who says only a few words there.
    told = Testimony(answered=Counter(), said=Counter())
    called = called_by(people)
    speaking = [turn.speaker if reach(turn.said) >= LEAST_SAID else None for turn in turns]
    around = [None, *speaking, None]
    for number, turn in enumerate(turns):
        before, after = around[number], around[number + 2]
        at_end: dict[SpeakerName, bool] = {}
        for mention in mentions(turn.said, called):
            if is_own(mention):
                if turn.speaker is not None:
                    told.answered[turn.speaker, mention.name] += OWN_NAME_WEIGHT
                continue
            if tells_nothing(mention):
                continue
            if turn.speaker is not None:
                told.said[turn.speaker, mention.name] += 1
            near_start, near_end = is_near(mention, turn)
            if before is not None and near_start and calls(mention):
                told.answered[before, mention.name] += 1
            if near_end:
                at_end[mention.name] = at_end.get(mention.name, False) or calls(mention)
        match list(at_end.items()):
            case [(name, True)] if after is not None:
                told.answered[after, name] += 1
    return told


def own_names(turns: list[Said], speaker: SpeakerId) -> list[str]:
    # The names of several words that a speaker gives as their own, in a script that has capitals.
    followed = [
        words
        for turn in turns
        if turn.speaker == speaker
        for words in OWN_NAME_GIVEN.findall(turn.said)
    ]
    names = [capitalised(words.split()) for words in followed]
    return [WORD_GAP.join(name) for name in names if len(name) > 1]


def capitalised(words: list[str]) -> list[str]:
    # The words that begin with a capital letter, up to one that does not or that a mark follows.
    name: list[str] = []
    for word in words:
        if not word[0].isupper():
            break
        name.append(word.strip(".,!?;:"))
        if WORD_ENDS.search(word):
            break
    return name


def best_matches(
    speakers: list[SpeakerId], names: list[SpeakerName], weight: Callable[[SpeakerId, str], int]
) -> list[dict[SpeakerId, SpeakerName]]:
    # The ways to give the names to the speakers, one each, that what is told speaks for most.
    matches = [
        (sum(map(weight, bearers, names)), dict(zip(bearers, names, strict=True)))
        for bearers in permutations(speakers, len(names))
    ]
    most = max(total for total, _ in matches)
    return [match for total, match in matches if total == most]
