import json
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from enum import StrEnum
from http import HTTPStatus
from threading import Barrier, Event
from typing import Any
from uuid import uuid4

import httpx2
from hypothesis import strategies as st
from pydantic import BaseModel

from tests.conversation import held
from tests.model_standin import Asked, Finish, Rejection, Reply, Responder, by_request
from tests.recordings import WITNESS, Published, Recordings, Talk, introduction
from tests.service import BLOCKS_KEY, USER_ROLE, App, given_json, stand
from tests.subscribing import answered, waited_for

# The naming of a recording's speakers: what the stand-in model is asked and answers, and what the
# service answers of the recording and of the names its speakers go by.

# What the model is given to name a recording's speakers from has these keys.
EXCERPTS = "excerpts"
TITLE = "title"
CHANNEL = "channel"
DESCRIPTION = "description"
# The most characters of each of the texts that announce a recording that are told.
MOST_TOLD = 1500
REFUSED = Rejection(status=HTTPStatus.BAD_REQUEST, body='{"error": {"message": "refused"}}')
# How a reply that names speakers begins.
BEGUN = '{"voices": ['
# The ways a model fails to name speakers: its endpoint refuses the request, its reply ends badly,
# or is of no form that names them.
ENDINGS: dict[str, Reply | Rejection] = {
    f"a reply that ends {finish}": Reply(pieces=[BEGUN], finish=finish)
    for finish in Finish
    if finish is not Finish.STOPPED
}
FAILURES: dict[str, Reply | Rejection] = {
    **ENDINGS,
    "a request refused": REFUSED,
    "a key refused": Rejection(status=HTTPStatus.UNAUTHORIZED, body="no such key"),
    "a fault of the endpoint": Rejection(status=HTTPStatus.INTERNAL_SERVER_ERROR, body="<html>"),
    "a refusal of the model": Reply(pieces=["I cannot say."], refused=True),
    "a reply of no words": Reply(pieces=[]),
    "a reply that is not JSON": Reply(pieces=["The speakers are Ann and Boris."]),
    "a reply of another form": Reply(pieces=['{"speakers": ["Ann Lee"]}']),
    "a reply that is a list": Reply(pieces=["[]"]),
    "a reply that names nobody": Reply(pieces=['{"voices": []}']),
    "a reply in white space": Reply(pieces=[" " * 400]),
    "a reply without its tokens": Reply(pieces=['{"voices": []}'], metered=False),
}


# What the model is asked, and answers.


def asked_in_json(asked: Asked, key: str) -> list[dict[str, Any]]:
    # What a request gives the model in JSON with the key given.
    given = [given_json(text) for role, text in asked.messages() if role == USER_ROLE]
    return [told for told in given if isinstance(told, dict) and key in told]


def material_of(asked: Asked) -> list[dict[str, Any]]:
    # What a request gives the model to name a recording's speakers from; nothing where it asks
    # for something else.
    return asked_in_json(asked, EXCERPTS)


def materials_given(app: App) -> list[dict[str, Any]]:
    # What the model was given to name speakers from, each time since it was told what to answer.
    return [material for asked in app.model.asked() for material in material_of(asked)]


def namings_asked(app: App, title: str) -> list[dict[str, Any]]:
    # The same of the recording that goes by the title.
    return [material for material in materials_given(app) if material[TITLE] == title]


def documents_given(app: App) -> list[dict[str, Any]]:
    # The documents the model was given since it was told what to answer, each as the JSON that
    # gives its title and its blocks.
    return [told for asked in app.model.asked() for told in asked_in_json(asked, BLOCKS_KEY)]


def naming(names: dict[str, str]) -> Reply:
    # A reply that names the speakers of these ids so, by names that nothing told of the recording
    # writes.
    voices = [
        {"speaker": speaker, "told_by": introduction(name), "who": name, "written": None}
        for speaker, name in names.items()
    ]
    return Reply(pieces=[json.dumps({"voices": voices}, ensure_ascii=False)])


def answering(names: dict[str, dict[str, str]]) -> Responder:
    # A model that names the speakers of the recordings of these titles, and refuses all else.
    def respond(asked: Asked) -> Reply | Rejection:
        named = [names.get(material[TITLE], {}) for material in material_of(asked)]
        return naming(named[0]) if named and named[0] else REFUSED

    return respond


# What the service answers of a recording.


class ReadRecording(BaseModel):
    # A recording's item, and the document it was read into.
    item: str
    document: str


def settled(app: App, item: str) -> ReadRecording:
    # The recording once its reading has settled, which does not wait for the model.
    entry = app.settled(item)
    assert stand(entry) == "read/settled", f"a recording was not read: {entry['reading']}"
    return ReadRecording(item=item, document=entry["reading"]["document"])


def imported(app: App, published: Published) -> ReadRecording:
    entry = answered(app.link(published.address), "importing a recording by its address")
    return settled(app, entry["id"])


def read_again(app: App, item: str) -> ReadRecording:
    answered(app.client.post(f"/api/items/{item}/reading"), "reading a recording again")
    return settled(app, item)


def document_view(app: App, item: str) -> dict[str, Any]:
    view: dict[str, Any] = answered(
        app.client.get(f"/api/items/{item}/document"), "answering a recording's document"
    )
    return view


def speakers_view(app: App, document: str) -> dict[str, Any]:
    view: dict[str, Any] = answered(
        app.client.get(f"/api/documents/{document}/speakers"), "answering a recording's speakers"
    )
    return view


def names_of_document(app: App, read: ReadRecording) -> dict[str, str]:
    names: dict[str, str] = speakers_view(app, read.document)["names"]
    return names


def names_settled(app: App, read: ReadRecording) -> dict[str, str]:
    # The names the speakers go by once none is awaited.
    view = waited_for(
        lambda: speakers_view(app, read.document),
        lambda view: not view["awaited"],
        "K2: the end of a naming, after which no names are awaited,",
    )
    names: dict[str, str] = view["names"]
    return names


# The names the reader gives.

# The most characters of a name that is taken.
MOST_CHARACTERS = 120
# Characters that show nothing: white space, control characters, characters that Unicode has
# ignored where they are shown, and blank letters and symbols, by their code points.
NOTHING_SHOWN = {
    "white space": (
        *range(0x09, 0x0E), 0x20, 0x85, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029,
        0x202F, 0x205F, 0x3000,
    ),
    "control characters": (*range(0x09), *range(0x0E, 0x20), *range(0x7F, 0xA0)),
    "ignored characters": (
        0xAD, 0x34F, 0x61C, 0x180E, *range(0x200B, 0x2010), *range(0x202A, 0x202F),
        *range(0x2060, 0x2065), *range(0x2066, 0x2070), *range(0xFE00, 0xFE10), 0xFEFF,
        *range(0xE0020, 0xE0080), *range(0xE0100, 0xE01F0),
    ),
    "blank letters": (0x115F, 0x1160, 0x3164, 0xFFA0, 0x2800),
}  # fmt: skip
unshown_characters = st.sampled_from(sorted(NOTHING_SHOWN)).flatmap(
    lambda kind: st.sampled_from(NOTHING_SHOWN[kind]).map(chr)
)
unshown_names = st.lists(unshown_characters, max_size=MOST_CHARACTERS).map("".join)
shown_characters = st.characters(
    categories=("L", "N", "P", "S"),
    exclude_characters="".join(map(chr, NOTHING_SHOWN["blank letters"])),
)
# Any characters but those that count as white space, to Unicode or to Python.
unspaced_characters = st.characters(
    exclude_categories=["Cs", "Z"],
    exclude_characters="\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f\x85",
)


def names_of(least: int, most: int) -> st.SearchStrategy[str]:
    # Names of least to most characters, two at least, the first and the last of which show
    # something, with any characters between them but white space.
    return st.builds(
        lambda first, middle, last: f"{first}{middle}{last}",
        shown_characters,
        st.text(unspaced_characters, min_size=least - 2, max_size=most - 2),
        shown_characters,
    )


# Names that show something, on one line, of up to as many characters as are taken, among them such
# as another speaker may go by; and the white space that may stand between the words of one.
name_words = st.lists(shown_characters | names_of(2, 8), min_size=2, max_size=4)
given_names = st.one_of(
    shown_characters,
    names_of(2, 12),
    name_words.map(" ".join),
    names_of(MOST_CHARACTERS, MOST_CHARACTERS),
    st.sampled_from(("Ann Lee", "Ann", "Boris Vale", "王小明", "说话人 1", "说话人 2")),
)
long_names = names_of(MOST_CHARACTERS + 1, MOST_CHARACTERS + 30)
white_space = st.text(st.sampled_from(NOTHING_SHOWN["white space"]).map(chr), max_size=3)


def rename(app: App, document: str, speaker: str, name: str) -> httpx2.Response:
    return app.client.patch(f"/api/documents/{document}/speakers/{speaker}", json={"name": name})


def names_by_voice(
    talk: Talk, names: st.SearchStrategy[str], least: int = 1
) -> st.SearchStrategy[dict[int, str]]:
    # Names for some of a recording's voices, or for all.
    return st.dictionaries(
        st.integers(0, len(talk.ids) - 1), names, min_size=least, max_size=len(talk.ids)
    )


def give(app: App, read: ReadRecording, talk: Talk, given_to: dict[int, str]) -> None:
    for voice, name in given_to.items():
        answered(rename(app, read.document, talk.ids[voice], name), "naming a speaker")


def known_by(talk: Talk, given_to: dict[int, str]) -> dict[str, str]:
    # What the speakers of a recording are to go by where the voices given names go by them, and
    # the others by their numbers.
    return talk.numbered() | {talk.ids[voice]: name for voice, name in given_to.items()}


def numbers_known_by(talk: Talk, given_to: dict[int, str]) -> dict[str, int]:
    # The numbers of the speakers of a recording who go by them where the voices given names go
    # by those.
    named = {talk.ids[voice] for voice in given_to}
    return {speaker: number for speaker, number in talk.numbers().items() if speaker not in named}


def at_once(*done: Callable[[], object]) -> None:
    # What is to be done is done at the same moment, each from a thread of its own.
    barrier = Barrier(len(done))

    def doing(do: Callable[[], object]) -> None:
        barrier.wait()
        do()

    with ThreadPoolExecutor(max_workers=len(done)) as pool:
        list(pool.map(doing, done))


def renaming(app: App, read: ReadRecording, speaker: str, name: str) -> Callable[[], object]:
    return lambda: answered(rename(app, read.document, speaker, name), "naming a speaker")


# The naming under way.


def asked_to_name(app: App, published: Published, times: int = 1) -> None:
    # Returns once the model has been asked to name the recording's speakers so many times.
    waited_for(
        lambda: len(namings_asked(app, published.title)),
        lambda asked: asked >= times,
        "asking the model to name a recording's speakers",
    )


def namings_ended(app: App, recordings: Recordings) -> None:
    # Returns once the naming of a recording imported now has ended. Recordings are named one
    # after another, so by then the model was asked whatever it was to be asked before.
    names_settled(app, imported(app, recordings.publish(app, WITNESS)))


@contextmanager
def naming_held(app: App, recordings: Recordings, reply: Reply) -> Iterator[Event]:
    # The model writes the first piece of the reply and waits until the test opens the gate. No
    # naming that was begun before is under way as it begins, and none once it ends.
    app.model.reset(answering({}))
    namings_ended(app, recordings)
    with held(app.model, reply) as gate:
        yield gate
    namings_ended(app, recordings)


class First(StrEnum):
    # How the model's first reply ends, which leaves speakers to be named.
    FAILING = "failing"
    NAMING_ONE = "naming one speaker"


def asked_twice(app: App, first: First, names: dict[str, str], gates: tuple[Event, Event]) -> None:
    # The model ends its first reply, which names one speaker or fails, once the first gate opens,
    # and its second, which names them all, once the second gate does.
    replies = {
        First.FAILING: Reply(pieces=[BEGUN], finish=Finish.FAILED, gate=gates[0]),
        First.NAMING_ONE: naming(dict([next(iter(names.items()))])).model_copy(
            update={"gate": gates[0]}
        ),
    }
    second = naming(names).model_copy(update={"gate": gates[1]})
    app.model.reset(by_request([replies[first], second]))


# Services a test starts of its own.


def new_folder() -> str:
    # A folder for a library of its own.
    return f"library-{uuid4().hex}"


@contextmanager
def stopped_after(app: App) -> Iterator[App]:
    # The service is stopped at the end, unless it was before, and the connections to its library
    # are closed: one that is not stopped holds threads that the tests' process would wait for, and
    # a connection left open warns of it in whichever test it is thrown away.
    try:
        yield app
    finally:
        if app.running:
            app.stop()
        app.store.close()
