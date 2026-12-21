# An owner's preferences: the language of the interface, the reading language that
# translations are made into and digests written in, the models asked where a request names
# none, whether opening an item translates it, and whether the flash of an item a subscription
# brings is written once it is read in. An owner keeps only what they chose; a preference left
# unchosen follows its default, so that a change of the setting it defaults to reaches every
# owner who never chose.
import sqlalchemy
from pydantic import BaseModel, Field

from infonium.language_model import ReasoningEffort
from infonium.languages import LANGUAGES_BY_NAME
from infonium.library import OwnerTransaction, metadata, replacing_insert
from infonium.words import InterfaceLanguage

# Stored with every row, as the library's tables do.
PREFERENCE_FORMAT = 1

# What each owner has chosen, in one row.
preference_table = sqlalchemy.Table(
    "preference",
    metadata,
    sqlalchemy.Column("owner", sqlalchemy.String, primary_key=True),
    sqlalchemy.Column("format", sqlalchemy.Integer, nullable=False),
    sqlalchemy.Column("body", sqlalchemy.String, nullable=False),
)


DEFAULT_INTERFACE_LANGUAGE = InterfaceLanguage.CHINESE
DEFAULT_TRANSLATE_ON_OPENING = False
DEFAULT_AUTO_FLASH = False
DEFAULT_AUTO_PDF_WORKS = True


class Chosen(BaseModel):
    # What an owner chose; none where they chose nothing. A model or language is kept as it
    # was chosen, offered or not since.
    interface_language: InterfaceLanguage | None = None
    reading_language: str | None = None
    translation_model: str | None = None
    answering_model: str | None = None
    chat_efforts: dict[str, ReasoningEffort] = Field(default_factory=dict)
    translate_on_opening: bool | None = None
    auto_flash: bool | None = None
    auto_pdf_works: bool | None = None


class Preferences(BaseModel):
    # The preferences as they apply to an owner, every one of them.
    interface_language: InterfaceLanguage
    reading_language: str
    translation_model: str
    answering_model: str
    chat_efforts: dict[str, ReasoningEffort]
    translate_on_opening: bool
    auto_flash: bool
    auto_pdf_works: bool


class Defaults(BaseModel):
    # What a preference is where its owner chose nothing, or chose what can no longer be had,
    # from the settings; and the models that can be had: those offered that can be reached.
    reading_language: str
    translation_model: str
    answering_model: str
    usable_models: list[str]
    chat_efforts: dict[str, list[ReasoningEffort]]


def applied_model(chosen: str | None, default: str, usable: list[str]) -> str:
    # The model that applies: the one chosen, unless it is no longer offered or cannot be
    # reached, where it gives way to its default.
    match chosen:
        case str() if chosen in usable:
            return chosen
        case _:
            return default


def applied(chosen: Chosen, defaults: Defaults) -> Preferences:
    match chosen.reading_language:
        case str() as reading_language if reading_language in LANGUAGES_BY_NAME:
            language = reading_language
        case _:
            language = defaults.reading_language
    return Preferences(
        interface_language=chosen.interface_language or DEFAULT_INTERFACE_LANGUAGE,
        reading_language=language,
        translation_model=applied_model(
            chosen.translation_model, defaults.translation_model, defaults.usable_models
        ),
        answering_model=applied_model(
            chosen.answering_model, defaults.answering_model, defaults.usable_models
        ),
        chat_efforts={
            name: effort
            for name, effort in chosen.chat_efforts.items()
            if effort in defaults.chat_efforts.get(name, [])
        },
        translate_on_opening=(
            DEFAULT_TRANSLATE_ON_OPENING
            if chosen.translate_on_opening is None
            else chosen.translate_on_opening
        ),
        auto_pdf_works=(
            DEFAULT_AUTO_PDF_WORKS if chosen.auto_pdf_works is None else chosen.auto_pdf_works
        ),
        auto_flash=DEFAULT_AUTO_FLASH if chosen.auto_flash is None else chosen.auto_flash,
    )


class PreferenceShelf:
    # What one owner chose, read and written in one transaction.
    def __init__(self, transaction: OwnerTransaction) -> None:
        self.connection = transaction.connection
        self.owner = transaction.owner

    def chosen(self) -> Chosen:
        body = self.connection.execute(
            sqlalchemy.select(preference_table.c.body).where(preference_table.c.owner == self.owner)
        ).scalar_one_or_none()
        return Chosen() if body is None else Chosen.model_validate_json(body)

    def keep(self, chosen: Chosen) -> None:
        self.connection.execute(
            replacing_insert(
                preference_table,
                {
                    preference_table.c.owner: self.owner,
                    preference_table.c.format: PREFERENCE_FORMAT,
                    preference_table.c.body: chosen.model_dump_json(),
                },
            )
        )
