from pydantic import BaseModel

from infonium.document import CHINESE_MARKS

# The languages that translations are made into and digests are written in, in the order a
# reader is offered them. A language is known by its name, which the models are told and
# under which a translation is kept, so that the translations kept under 简体中文 before a
# reader could choose stay theirs; its tag, of BCP 47, marks the text written in it.
UNKNOWN_LANGUAGE = "{given!r} is not a reading language: the languages offered are {offered}"
MARKS_RULE = ": in {language}, with the marks {marks} and never a comma or a colon of Latin script"
# The languages the instructions name an example in.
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
    gloss: Gloss | None
    marks: Marks | None


SIMPLIFIED_CHINESE_GLOSS = Gloss(
    example="Fresnel lens\N{FULLWIDTH LEFT PARENTHESIS}菲涅尔透镜\N{FULLWIDTH RIGHT PARENTHESIS}",
    language=CHINESE,
)
TRADITIONAL_CHINESE_GLOSS = Gloss(
    example="Fresnel lens\N{FULLWIDTH LEFT PARENTHESIS}菲涅耳透鏡\N{FULLWIDTH RIGHT PARENTHESIS}",
    language=CHINESE,
)
# Japanese has examples of its own: shown the Chinese ones, translations into it were
# punctuated with the Chinese comma and glossed two terms with the terms themselves, Rabin
# fingerprint with Rabin fingerprint. A language written with the marks of Latin script is
# shown none: told to write a digest of a Chinese document in English, and one in Français,
# each punctuated as its language is written "in Chinese, with the marks", the model wrote
# both in Chinese, and without those words the one in English in English. The languages
# that take a gloss and have no example of their own are shown the Chinese one, which no
# translation into them has tried.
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
        name="简体中文", tag="zh-Hans", gloss=SIMPLIFIED_CHINESE_GLOSS, marks=CHINESE_PUNCTUATION
    ),
    ReadingLanguage(
        name="繁體中文", tag="zh-Hant", gloss=TRADITIONAL_CHINESE_GLOSS, marks=CHINESE_PUNCTUATION
    ),
    ReadingLanguage(name="English", tag="en", gloss=None, marks=None),
    ReadingLanguage(name="日本語", tag="ja", gloss=JAPANESE_GLOSS, marks=JAPANESE_PUNCTUATION),
    ReadingLanguage(name="한국어", tag="ko", gloss=SIMPLIFIED_CHINESE_GLOSS, marks=None),
    ReadingLanguage(name="Français", tag="fr", gloss=SIMPLIFIED_CHINESE_GLOSS, marks=None),
    ReadingLanguage(name="Español", tag="es", gloss=SIMPLIFIED_CHINESE_GLOSS, marks=None),
    ReadingLanguage(name="Deutsch", tag="de", gloss=SIMPLIFIED_CHINESE_GLOSS, marks=None),
    ReadingLanguage(name="Italiano", tag="it", gloss=SIMPLIFIED_CHINESE_GLOSS, marks=None),
    ReadingLanguage(name="Português", tag="pt", gloss=SIMPLIFIED_CHINESE_GLOSS, marks=None),
    ReadingLanguage(name="Русский", tag="ru", gloss=SIMPLIFIED_CHINESE_GLOSS, marks=None),
    ReadingLanguage(name="Suomi", tag="fi", gloss=SIMPLIFIED_CHINESE_GLOSS, marks=None),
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


def named_language(given: str) -> str:
    # The name of the reading language given by its name, or by its tag in any letter case,
    # as BCP 47 compares tags.
    for language in READING_LANGUAGES:
        if given == language.name or given.casefold() == language.tag.casefold():
            return language.name
    offered = ", ".join(f"{language.name} ({language.tag})" for language in READING_LANGUAGES)
    raise ValueError(UNKNOWN_LANGUAGE.format(given=given, offered=offered))


def offered_language(name: str) -> str:
    # A reading language chosen by its name.
    if name not in LANGUAGES_BY_NAME:
        offered = ", ".join(language.name for language in READING_LANGUAGES)
        raise ValueError(UNKNOWN_LANGUAGE.format(given=name, offered=offered))
    return name


def reading_language(name: str) -> ReadingLanguage:
    return LANGUAGES_BY_NAME[name]
