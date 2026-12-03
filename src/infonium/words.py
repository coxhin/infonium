from enum import StrEnum

from pydantic import BaseModel


class InterfaceLanguage(StrEnum):
    # The language of the interface's own words.
    CHINESE = "zh"
    ENGLISH = "en"


class Words(BaseModel):
    # Words the service writes for the interface, one value for each interface language, as
    # the interface writes its own; the interface says those of the language on show.
    zh: str
    en: str
