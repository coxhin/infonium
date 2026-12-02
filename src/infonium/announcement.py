from typing import Annotated

from pydantic import BaseModel, BeforeValidator

# How much of a text that announces a recording is kept: a title is a line, and who speaks in a
# recording stands at the start of a description, before its links, its chapters and its notices.
ANNOUNCED_CHARACTERS = 1500


def announced_text(given: object) -> str:
    # A text as a site or a feed gives it, or none where it gives something else. Half a pair of
    # surrogates, which a text cut inside an emoji holds and which cannot be written out again,
    # becomes a replacement character.
    if not isinstance(given, str):
        return ""
    whole = given.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return whole[:ANNOUNCED_CHARACTERS]


AnnouncedText = Annotated[str, BeforeValidator(announced_text)]


class Announcement(BaseModel):
    # What is told of a recording beside it: its title, the channel or the show it belongs to,
    # and its description, the last two empty where nothing is told.
    title: AnnouncedText
    channel: AnnouncedText
    description: AnnouncedText

    def text(self) -> str:
        return "\n".join([self.title, self.channel, self.description])
