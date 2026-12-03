from pydantic import BaseModel

# The languages that translations are made into and digests are written in, in the order a
# reader is offered them. A language is known by its name, which the models are told and
# under which a translation is kept, so that the translations kept under 简体中文 before a
# reader could choose stay theirs; its tag, of BCP 47, marks the text written in it.
UNKNOWN_LANGUAGE = "{given!r} is not a reading language: the languages offered are {offered}"
# The language the instructions name a gloss's example in.
CHINESE = "Chinese"


class Gloss(BaseModel):
    # How the instructions show a translation glossing a term kept in English at its first
    # use: the term with the word for it in brackets after it, and the language of the word.
    example: str
    language: str


class ReadingLanguage(BaseModel):
    # A language whose terms kept in English are words of its own takes no gloss.
    name: str
    tag: str
    gloss: Gloss | None


SIMPLIFIED_CHINESE_GLOSS = Gloss(
    example="Fresnel lens\N{FULLWIDTH LEFT PARENTHESIS}菲涅尔透镜\N{FULLWIDTH RIGHT PARENTHESIS}",
    language=CHINESE,
)
TRADITIONAL_CHINESE_GLOSS = Gloss(
    example="Fresnel lens\N{FULLWIDTH LEFT PARENTHESIS}菲涅耳透鏡\N{FULLWIDTH RIGHT PARENTHESIS}",
    language=CHINESE,
)
READING_LANGUAGES = (
    ReadingLanguage(name="简体中文", tag="zh-Hans", gloss=SIMPLIFIED_CHINESE_GLOSS),
    ReadingLanguage(name="繁體中文", tag="zh-Hant", gloss=TRADITIONAL_CHINESE_GLOSS),
    ReadingLanguage(name="English", tag="en", gloss=None),
    ReadingLanguage(name="日本語", tag="ja", gloss=SIMPLIFIED_CHINESE_GLOSS),
    ReadingLanguage(name="한국어", tag="ko", gloss=SIMPLIFIED_CHINESE_GLOSS),
    ReadingLanguage(name="Français", tag="fr", gloss=SIMPLIFIED_CHINESE_GLOSS),
    ReadingLanguage(name="Español", tag="es", gloss=SIMPLIFIED_CHINESE_GLOSS),
    ReadingLanguage(name="Deutsch", tag="de", gloss=SIMPLIFIED_CHINESE_GLOSS),
    ReadingLanguage(name="Italiano", tag="it", gloss=SIMPLIFIED_CHINESE_GLOSS),
    ReadingLanguage(name="Português", tag="pt", gloss=SIMPLIFIED_CHINESE_GLOSS),
    ReadingLanguage(name="Русский", tag="ru", gloss=SIMPLIFIED_CHINESE_GLOSS),
    ReadingLanguage(name="Suomi", tag="fi", gloss=SIMPLIFIED_CHINESE_GLOSS),
)
LANGUAGES_BY_NAME = {language.name: language for language in READING_LANGUAGES}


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
