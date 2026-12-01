from collections.abc import Iterable, Sequence
from itertools import pairwise

from hypothesis import strategies as st
from pydantic import BaseModel

from infonium.announcement import Announcement
from infonium.document import SpeakerId
from infonium.speakers.names import NamedVoice, VoiceNames, recognised
from infonium.transcript import Utterance
from tests.voices import VOICES, Script, scripts, utterance

# What is said in a recording of who its speakers are, what announces it, and what a model replies
# that they are called, as the judgments of their names make it up.

UNANNOUNCED = Announcement(title="", channel="", description="")
# What shows nothing, and so is no name.
NO_NAMES = (
    "",
    " ",
    "\t\n",
    "\u200b",
    "\u2060\ufeff",
    "\u00ad",
    "\u3164",
    "\u2800",
    " \u3000\u200d",
)
COMMA = "\N{FULLWIDTH COMMA}"
CURLY = "\N{RIGHT SINGLE QUOTATION MARK}"
# No name is said within another, nor in what is said of no one.
NAMES_IN_LETTERS = (
    "Ann Lee",
    "Boris Vian",
    "Celia Moreau",
    "Zoë Ørsted",
    "Łukasz Żak",
    "Анна Орлова",
    "Émile O'Brien",
    "Greta Smith-Jones",
    "Hugo",
    "Åsa",
)
NAMES_IN_CHINESE = ("李明", "王小波", "欧阳娜娜")
NAMES = (*NAMES_IN_LETTERS, *NAMES_IN_CHINESE)
OUTSIDERS = ("Carl Sagan", "Марк Твен", "鲁迅", "Olga")
OF_NO_ONE = {
    Script.SPACED: (
        "The river was high that year.",
        "We read the second chapter again.",
        "That is how the ledger was kept, and nobody knew what to make of it.",
        "And then it rained for a week.",
    ),
    Script.UNSPACED: ("今天的天气很好。", "我们先说第一个问题。", "后来大家都走了。"),
}
OF_SOMEONE = {
    Script.SPACED: (
        "{name} wrote about it last year.",
        "We never met {name} after that.",
        "It is all in the letters of {name}.",
    ),
    Script.UNSPACED: ("{name}去年来过这里。", "我读过{name}写的书。", "他们都不认识{name}。"),
}
OWN_NAME = {
    Script.SPACED: (
        "I'm {name}",
        f"I{CURLY}m {{name}}",
        "I am {name}",
        "my name is {name}",
        "My name is {name}",
        "my name's {name}",
        "I'm your host, {name}",
    ),
    Script.UNSPACED: ("我是{name}", "我叫{name}", "我是主持人{name}"),
}
BEFORE_OWN_NAME = {
    Script.SPACED: ("", "Hello, ", "Hello everyone, ", "Welcome back. "),
    Script.UNSPACED: ("", f"大家好{COMMA}", "大家好", "欢迎收听。"),
}
AFTER_OWN_NAME = {
    Script.SPACED: (".", ", and this is the evening show.", " and we talk of books."),
    Script.UNSPACED: ("。", f"{COMMA}欢迎收听。", "欢迎收听。", "今天我们聊聊书。"),
}
# How a speaker gives their own name after a greeting, with up to two words between.
GREETED = tuple(
    f"{greeting}, {opening} {{name}}{after}"
    for greeting in ("Hello", "Hi everyone", "hey", "GOOD MORNING", "Good evening dear friends")
    for opening in ("it's", f"it{CURLY}s", "this is")
    for after in (".", " with a special episode.", " and we talk of books.")
)
# The sentences in which a speaker gives their own name; in Chinese the name often touches other
# characters.
INTRODUCTIONS = {
    script: (
        *(GREETED if script is Script.SPACED else ()),
        *(
            f"{before}{form}{after}"
            for before in BEFORE_OWN_NAME[script]
            for form in OWN_NAME[script]
            for after in AFTER_OWN_NAME[script]
        ),
        *(f"{{name}} here{after}" for after in AFTER_OWN_NAME[script] if script is Script.SPACED),
    )
    for script in Script
}
CALLED_AT_THE_END = {
    Script.SPACED: ("What do you think, {name}?", "Is that so, {name}?", "Thanks, {name}."),
    Script.UNSPACED: (
        f"你怎么看{COMMA}{{name}}\N{FULLWIDTH QUESTION MARK}",
        f"谢谢{COMMA}{{name}}。",
    ),
}
CALLED_AT_THE_START = {
    Script.SPACED: ("Well, {name}, that is so.", "Yes, {name}, and not for the first time."),
    Script.UNSPACED: (
        f"嗯{COMMA}{{name}}{COMMA}就是这样。",
        f"对{COMMA}{{name}}{COMMA}我也这么想。",
    ),
}
SOMEONES_OWN = {
    Script.SPACED: (
        "I'm {name}'s producer.",
        "I am {name}'s sister, and we read the letters.",
        f"I{CURLY}m {{name}}{CURLY}s producer.",
        "Hey, it's {name}'s show.",
        "Hello everyone, this is {name}'s producer.",
    ),
    Script.UNSPACED: ("我是{name}的同事。", "我是{name}的朋友今天我们聊聊书。"),
}


# What tells nothing of who says it, in English: what may be given as one's own name or another's,
# and what is part of a show's name.
TELLING_NOTHING = (
    "This is {name}.",
    "And this is {name}, as you know.",
    "It's {name}.",
    f"I think it{CURLY}s {{name}}.",
    "We are back on The {name} Podcast.",
    "You hear The {name} Show, as every week.",
)


class Line(BaseModel):
    # What a voice says before another does, sentence by sentence.
    speaker: SpeakerId | None
    said: list[str]


class Talk(BaseModel):
    # What is said in a recording, in captions of so many words, and what its speakers are called.
    script: Script
    lines: list[Line]
    names: dict[SpeakerId, str]
    caption: int

    def utterances(self) -> list[Utterance]:
        # The talk as captions give it: one ends anywhere between two words, in Chinese after a
        # sentence.
        said = [
            (line.speaker, self.script.value.join(words[at : at + self.caption]))
            for line in self.lines
            for words in [" ".join(line.said).split() if self.script.value else line.said]
            for at in range(0, len(words), self.caption)
        ]
        return [
            utterance(text, 64 * number, 64 * number + 64).model_copy(update={"speaker": speaker})
            for number, (speaker, text) in enumerate(said)
        ]


@st.composite
def talks(
    draw: st.DrawFn,
    names: Sequence[str] = NAMES,
    languages: st.SearchStrategy[Script] = scripts,
) -> Talk:
    # A talk of two to five speakers, of the names given, in which nobody says who they are, and a
    # voice that is none of theirs may speak too. Other people are spoken of.
    script = draw(languages)
    called = draw(
        st.lists(st.sampled_from(names), min_size=2, max_size=min(5, len(names)), unique=True)
    )
    speakers = draw(st.permutations(VOICES))[: len(called)]
    more = draw(st.lists(st.sampled_from([*speakers, *speakers, None]), max_size=5))
    of_someone = st.sampled_from(
        [form.format(name=name) for form in OF_SOMEONE[script] for name in OUTSIDERS]
    )
    of_no_one = st.sampled_from(OF_NO_ONE[script])
    sentences = st.lists(st.one_of(of_no_one, of_someone), min_size=1, max_size=3)
    return Talk(
        script=script,
        lines=[
            Line(speaker=speaker, said=draw(sentences))
            for speaker in draw(st.permutations([*speakers, *more]))
        ],
        names=dict(zip(speakers, called, strict=True)),
        caption=draw(st.integers(2, 12)) if script is Script.SPACED else 1,
    )


@st.composite
def introducing(draw: st.DrawFn, talk: Talk, speakers: Sequence[SpeakerId]) -> Talk:
    # The talk, in which each of the speakers given says their own name, anywhere in what they say.
    told = talk.model_copy(deep=True)
    for speaker in speakers:
        line = draw(st.sampled_from([line for line in told.lines if line.speaker == speaker]))
        said = draw(st.sampled_from(INTRODUCTIONS[talk.script])).format(name=talk.names[speaker])
        line.said.insert(draw(st.integers(0, len(line.said))), said)
    return told


introduced = talks().flatmap(lambda talk: introducing(talk, list(talk.names)))


@st.composite
def gossip(draw: st.DrawFn, talk: Talk) -> Talk:
    # The talk, in which anyone says any of its speakers' names anywhere up to three times, of
    # someone, to someone, or as that of whose producer they are.
    told = talk.model_copy(deep=True)
    forms = [*OF_SOMEONE[talk.script], *CALLED_AT_THE_END[talk.script], *SOMEONES_OWN[talk.script]]
    saying = st.tuples(
        st.sampled_from(told.lines),
        st.sampled_from(forms),
        st.sampled_from(list(talk.names.values())),
    )
    for line, form, name in draw(st.lists(saying, max_size=3)):
        line.said.insert(draw(st.integers(0, len(line.said))), form.format(name=name))
    return told


# What is said at length, so that a turn has an end apart from its start.
AT_LENGTH = {script: list(OF_NO_ONE[script]) * 6 for script in Script}


def changes(talk: Talk) -> list[int]:
    # The lines of one speaker of a talk after which another of them speaks.
    return [
        number
        for number, (line, after) in enumerate(pairwise(talk.lines))
        if line.speaker and after.speaker and line.speaker != after.speaker
    ]


@st.composite
def called_at_the_end(draw: st.DrawFn, talk: Talk, name: str, place: int) -> Talk:
    # The talk, at the end of whose line of the number given, a long one, someone is called by the
    # name given, and whose next line is long too.
    told = talk.model_copy(deep=True)
    form = draw(st.sampled_from(CALLED_AT_THE_END[talk.script]))
    told.lines[place].said += [*AT_LENGTH[talk.script], form.format(name=name)]
    told.lines[place + 1].said += AT_LENGTH[talk.script]
    return told


@st.composite
def announcements(draw: st.DrawFn, names: Sequence[str]) -> Announcement:
    # What announces a recording, with any of the names given in any of its texts, or none.
    told = [" and ".join(draw(st.lists(st.sampled_from(names), max_size=3))) for _ in range(3)]
    return Announcement(title=f"A talk {told[0]}", channel=told[1], description=told[2])


# How a text that announces a recording may hold a name.
ANNOUNCED_AS = (
    "A talk with {name} of books.",
    "{name}",
    "({name}) The evening show",
    "{name}: books",
)


@st.composite
def announced_with(draw: st.DrawFn, names: Iterable[str]) -> Announcement:
    # What announces a recording, with each of the names given in one of its texts.
    told: list[list[str]] = [[], [], []]
    for name in names:
        told[draw(st.integers(0, 2))].append(draw(st.sampled_from(ANNOUNCED_AS)).format(name=name))
    title, channel, description = (" ".join(texts) for texts in told)
    return Announcement(title=title, channel=channel, description=description)


def reply(names: dict[SpeakerId, str]) -> VoiceNames:
    return VoiceNames(
        voices=[
            NamedVoice(speaker=speaker, told_by="what is said", who=name)
            for speaker, name in names.items()
        ]
    )


def names_found(
    talk: Talk, names: dict[SpeakerId, str], announced: Announcement = UNANNOUNCED
) -> dict[SpeakerId, str]:
    # Who the speakers of a talk are found to be, where the model gives them the names given.
    return recognised(talk.utterances(), announced, reply(names))


@st.composite
def replies(draw: st.DrawFn, talk: Talk) -> VoiceNames:
    # A reply that gives most of a talk's speakers their own names, and any of them another's,
    # somebody else's, what is no name, or none; and up to two names more, to any of them or to
    # speakers that the talk does not have.
    any_name = st.sampled_from([*talk.names.values(), *OUTSIDERS, *NO_NAMES])
    padded = any_name.map(lambda name: f" {name} ")
    voices = [
        NamedVoice(speaker=speaker, who=draw(st.one_of(*[st.just(name)] * 3, any_name, st.none())))
        for speaker, name in talk.names.items()
    ]
    more = st.builds(
        NamedVoice, speaker=st.sampled_from([*VOICES, "Ann"]), who=st.one_of(any_name, padded)
    )
    return VoiceNames(voices=draw(st.permutations([*voices, *draw(st.lists(more, max_size=2))])))
