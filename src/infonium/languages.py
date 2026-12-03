from pydantic import BaseModel
from pydantic_core import PydanticCustomError

from infonium.document import CHINESE_MARKS
from infonium.words import Words

# The languages that translations are made into and digests are written in, in the order a
# reader is offered them. A language is known by its name, which the models are told and
# under which a translation is kept, so that the translations kept under 简体中文 before a
# reader could choose stay theirs; its tag, of BCP 47, marks the text written in it; and a
# sentence of the interface names it in the interface's language.
UNKNOWN_LANGUAGE = "{given!r} is not a reading language: the languages offered are {offered}"
# What a refusal of a language not offered is called among the reasons a value is refused.
UNOFFERED_LANGUAGE = "unoffered_language"
MARKS_RULE = ": in {language}, with the marks {marks} and never a comma or a colon of Latin script"
# The languages the instructions name both an example of a gloss and the marks in.
CHINESE = "Chinese"
JAPANESE = "Japanese"
# The marks that Japanese is punctuated with, where Latin script has a comma, a full stop, a
# colon, an exclamation mark and a question mark; it has none for a semicolon.
JAPANESE_MARKS = (
    "\N{IDEOGRAPHIC COMMA}\N{IDEOGRAPHIC FULL STOP}\N{FULLWIDTH COLON}"
    "\N{FULLWIDTH EXCLAMATION MARK}\N{FULLWIDTH QUESTION MARK}"
)


class Gloss(BaseModel):
    # How the instructions show a translation glossing a term kept in English at its first
    # use: the term with the word for it in brackets after it, and the language of the word.
    example: str
    language: str


class Marks(BaseModel):
    # How the instructions show the punctuation of a language written with marks of its own:
    # the marks it writes where Latin script has its own, and the language of those shown.
    example: str
    language: str


class ReadingLanguage(BaseModel):
    # A language whose terms kept in English are words of its own takes no gloss, and one
    # written with the marks of Latin script is shown none.
    name: str
    tag: str
    interface_names: Words
    gloss: Gloss | None
    marks: Marks | None


# Each language that takes a gloss is shown one in its own words and brackets. Shown the
# Chinese example, translations into 日本語 were punctuated with the Chinese comma and glossed
# two terms with the terms themselves, Rabin fingerprint with Rabin fingerprint. A language
# written with the marks of Latin script is shown none: told to write a digest of a Chinese
# document in English, and one in Français, each punctuated as its language is written "in
# Chinese, with the marks", the model wrote both in Chinese, and without those words the one
# in English in English.
SIMPLIFIED_CHINESE_GLOSS = Gloss(
    example="Fresnel lens\N{FULLWIDTH LEFT PARENTHESIS}菲涅尔透镜\N{FULLWIDTH RIGHT PARENTHESIS}",
    language=CHINESE,
)
TRADITIONAL_CHINESE_GLOSS = Gloss(
    example="Fresnel lens\N{FULLWIDTH LEFT PARENTHESIS}菲涅耳透鏡\N{FULLWIDTH RIGHT PARENTHESIS}",
    language=CHINESE,
)
JAPANESE_GLOSS = Gloss(
    example=(
        "Fresnel lens\N{FULLWIDTH LEFT PARENTHESIS}フレネルレンズ\N{FULLWIDTH RIGHT PARENTHESIS}"
    ),
    language=JAPANESE,
)
CHINESE_PUNCTUATION = Marks(example=CHINESE_MARKS, language=CHINESE)
JAPANESE_PUNCTUATION = Marks(example=JAPANESE_MARKS, language=JAPANESE)
READING_LANGUAGES = (
    ReadingLanguage(
        name="简体中文",
        tag="zh-Hans",
        interface_names=Words(zh="简体中文", en="Simplified Chinese"),
        gloss=SIMPLIFIED_CHINESE_GLOSS,
        marks=CHINESE_PUNCTUATION,
    ),
    ReadingLanguage(
        name="繁體中文",
        tag="zh-Hant",
        interface_names=Words(zh="繁体中文", en="Traditional Chinese"),
        gloss=TRADITIONAL_CHINESE_GLOSS,
        marks=CHINESE_PUNCTUATION,
    ),
    ReadingLanguage(
        name="English",
        tag="en",
        interface_names=Words(zh="英文", en="English"),
        gloss=None,
        marks=None,
    ),
    ReadingLanguage(
        name="日本語",
        tag="ja",
        interface_names=Words(zh="日文", en="Japanese"),
        gloss=JAPANESE_GLOSS,
        marks=JAPANESE_PUNCTUATION,
    ),
    ReadingLanguage(
        name="한국어",
        tag="ko",
        interface_names=Words(zh="韩文", en="Korean"),
        gloss=Gloss(example="Fresnel lens(프레넬 렌즈)", language="Korean"),
        marks=None,
    ),
    ReadingLanguage(
        name="Français",
        tag="fr",
        interface_names=Words(zh="法文", en="French"),
        gloss=Gloss(example="Fresnel lens (lentille de Fresnel)", language="French"),
        marks=None,
    ),
    ReadingLanguage(
        name="Español",
        tag="es",
        interface_names=Words(zh="西班牙文", en="Spanish"),
        gloss=Gloss(example="Fresnel lens (lente de Fresnel)", language="Spanish"),
        marks=None,
    ),
    ReadingLanguage(
        name="Deutsch",
        tag="de",
        interface_names=Words(zh="德文", en="German"),
        gloss=Gloss(example="Fresnel lens (Fresnel-Linse)", language="German"),
        marks=None,
    ),
    ReadingLanguage(
        name="Italiano",
        tag="it",
        interface_names=Words(zh="意大利文", en="Italian"),
        gloss=Gloss(example="Fresnel lens (lente di Fresnel)", language="Italian"),
        marks=None,
    ),
    ReadingLanguage(
        name="Português",
        tag="pt",
        interface_names=Words(zh="葡萄牙文", en="Portuguese"),
        gloss=Gloss(example="Fresnel lens (lente de Fresnel)", language="Portuguese"),
        marks=None,
    ),
    ReadingLanguage(
        name="Русский",
        tag="ru",
        interface_names=Words(zh="俄文", en="Russian"),
        gloss=Gloss(example="Fresnel lens (линза Френеля)", language="Russian"),
        marks=None,
    ),
    ReadingLanguage(
        name="Suomi",
        tag="fi",
        interface_names=Words(zh="芬兰文", en="Finnish"),
        gloss=Gloss(example="Fresnel lens (Fresnel-linssi)", language="Finnish"),
        marks=None,
    ),
)
LANGUAGES_BY_NAME = {language.name: language for language in READING_LANGUAGES}


def marks_rule(language: ReadingLanguage) -> str:
    # What the instructions add, after the words that ask for a text punctuated as the
    # language is written, to show the marks it is written with.
    match language.marks:
        case Marks(example=example, language=marks_language):
            return MARKS_RULE.format(language=marks_language, marks=example)
        case None:
            return ""


def language_by_name_or_tag(given: str) -> str:
    # The name of the reading language given by its name, or by its tag in any letter case,
    # as BCP 47 compares tags.
    for language in READING_LANGUAGES:
        if given == language.name or given.casefold() == language.tag.casefold():
            return language.name
    offered = ", ".join(f"{language.name} ({language.tag})" for language in READING_LANGUAGES)
    raise PydanticCustomError(
        UNOFFERED_LANGUAGE, UNKNOWN_LANGUAGE.format(given=given, offered=offered)
    )


def language_by_name(name: str) -> str:
    # The name of a reading language given by its name alone.
    if name not in LANGUAGES_BY_NAME:
        offered = ", ".join(language.name for language in READING_LANGUAGES)
        raise PydanticCustomError(
            UNOFFERED_LANGUAGE, UNKNOWN_LANGUAGE.format(given=name, offered=offered)
        )
    return name


def reading_language(name: str) -> ReadingLanguage:
    return LANGUAGES_BY_NAME[name]
