import json
import subprocess
import sys
import wave
from datetime import UTC, datetime
from io import BytesIO
from itertools import accumulate, pairwise
from pathlib import Path

import httpx2
import pytest
from hypothesis import given
from hypothesis import strategies as st
from openai import OpenAI, OpenAIError
from pydantic import SecretStr

from infonium import intake, media, speakers, speech
from infonium.anchor import Citation, anchors_of
from infonium.citing import numbered_blocks
from infonium.document import Document, Paragraph, TimePlace, document_of
from infonium.language_model import LanguageModel
from infonium.library import Item, Link, Read, Settled
from infonium.recording import AudioTrack
from infonium.speakers import (
    NamedVoice,
    RecordingNames,
    SpeakerTurn,
    VoiceNames,
    floor_turns,
    verified_names,
    voice_labels,
    with_speakers,
)
from infonium.transcript import Transcript, Utterance, transcript_blocks
from tests.service import App, as_owner, new_owner


@pytest.mark.parametrize("captioned", [True, False])
def test_caption_and_recognition_paths_both_keep_their_voice_labels(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    captioned: bool,
) -> None:
    turns = [
        SpeakerTurn(speaker="speaker_0", start=0, end=2),
        SpeakerTurn(speaker="speaker_1", start=2, end=4),
    ]
    audio = AudioTrack(file=tmp_path / "sound.m4a", media_type="audio/mp4")
    transcript = Transcript(
        utterances=[
            Utterance(
                text="First person speaks. Second person answers.",
                moment=0,
                duration=4,
            )
        ]
    )
    fetched = (
        media.CaptionedMedia(title="Two voices", audio=audio, transcript=transcript)
        if captioned
        else media.UncaptionedMedia(title="Two voices", audio=audio)
    )
    monkeypatch.setattr(media, "fetch_media", lambda *args: fetched)
    monkeypatch.setattr(speakers, "diarize", lambda *args: turns)
    pcm = bytes(4 * speech.BYTES_PER_SECOND)
    monkeypatch.setattr(
        speech,
        "decoded",
        lambda _: (
            pcm[start : start + speech.SLIVER_BYTES]
            for start in range(0, len(pcm), speech.SLIVER_BYTES)
        ),
    )
    heard: list[float] = []

    def recognize(request: httpx2.Request) -> httpx2.Response:
        body = request.read()
        start = body.index(b"RIFF")
        with wave.open(BytesIO(body[start:]), "rb") as sound:
            duration = sound.getnframes() / sound.getframerate()
        heard.append(duration)
        return httpx2.Response(
            200,
            json={
                "segments": [
                    {
                        "text": f"Voice {len(heard)} speaks here.",
                        "start": 0,
                        "end": duration,
                        "no_speech_prob": 0,
                        "avg_logprob": 0,
                    }
                ]
            },
        )

    monkeypatch.setattr(
        speech,
        "OpenAI",
        lambda **options: OpenAI(
            **options,
            http_client=httpx2.Client(transport=httpx2.MockTransport(recognize)),
        ),
    )
    engines = intake.Engines(
        pdf=Path("unused"),
        browser=Path("unused"),
        recogniser=speech.Recogniser(
            base_url="http://speech.test/v1", api_key=SecretStr("unused"), model="test"
        ),
    )
    readout = intake.media_page_readout("https://youtube.com/watch?v=test", tmp_path, engines)
    assert [
        block.speaker for block in readout.extracted.blocks if isinstance(block, Paragraph)
    ] == ["speaker_0", "speaker_1"]
    assert readout.extracted.speakers == {"speaker_0": "说话人 1", "speaker_1": "说话人 2"}
    assert heard == ([] if captioned else [2.0, 2.0])


@st.composite
def conversations(draw: st.DrawFn) -> tuple[Transcript, list[SpeakerTurn]]:
    durations = draw(st.lists(st.integers(1, 15), min_size=1, max_size=30))
    moments = [0, *accumulate(durations)]
    utterances = [
        Utterance(
            text=draw(
                st.sampled_from(
                    [
                        "A first sentence. A second sentence.",
                        "第一句。第二句。",
                        "An unpunctuated sentence with words",
                        "A question? An answer!",
                        "🙂 Astral characters. More words.",
                    ]
                )
            ),
            moment=start,
            duration=duration,
        )
        for start, duration in zip(moments, durations, strict=False)
    ]
    boundaries = sorted(draw(st.sets(st.integers(0, moments[-1]), min_size=1, max_size=20)))
    ends = sorted({0, *boundaries, moments[-1]})
    turns = [
        SpeakerTurn(speaker=f"speaker_{number % 3}", start=start, end=end)
        for number, (start, end) in enumerate(pairwise(ends))
    ]
    return Transcript(utterances=utterances), turns


@given(conversations())
def test_speaker_assignment_preserves_every_character_and_playable_quotes(
    conversation: tuple[Transcript, list[SpeakerTurn]],
) -> None:
    original, turns = conversation
    assigned = with_speakers(original, turns)

    def compact(text: str) -> str:
        return "".join(text.split())

    assert compact(" ".join(u.text for u in assigned.utterances)) == compact(
        " ".join(u.text for u in original.utterances)
    )
    blocks = transcript_blocks(assigned)
    document = document_of(
        "item", "captions/1", "snapshot", "audio/mp4", blocks, speakers=voice_labels(assigned)
    )
    for number, block in enumerate(blocks):
        assert isinstance(block, Paragraph)
        for place in block.places:
            quote = block.text[place.start : place.end]
            anchors = anchors_of(document, [Citation(block_number=number, quote=quote)])
            assert anchors
            assert all(block.text[anchor.start : anchor.end] == anchor.quote for anchor in anchors)
            assert isinstance(place, TimePlace)
            assert (
                0
                <= place.moment
                <= original.utterances[-1].moment + original.utterances[-1].duration
            )
    restored = [
        Utterance(
            text=block.text[place.start : place.end],
            moment=place.moment,
            duration=place.duration,
            speaker=block.speaker,
        )
        for block in blocks
        if isinstance(block, Paragraph)
        for place in block.places
        if isinstance(place, TimePlace)
    ]
    assert restored == assigned.utterances


@given(conversations(), st.integers(1, 10))
def test_overlapping_captions_keep_their_words_and_their_spoken_order(
    conversation: tuple[Transcript, list[SpeakerTurn]],
    overlap: int,
) -> None:
    original, turns = conversation
    overlapping = Transcript(
        utterances=[
            utterance.model_copy(update={"duration": utterance.duration + overlap})
            for utterance in original.utterances
        ]
    )
    assigned = with_speakers(overlapping, turns)
    assert "".join("".join(u.text.split()) for u in assigned.utterances) == "".join(
        "".join(u.text.split()) for u in overlapping.utterances
    )
    assert all(a.moment <= b.moment for a, b in pairwise(assigned.utterances))


@given(conversations(), st.integers(1, 10000))
def test_moving_a_recording_in_time_moves_only_its_times(
    conversation: tuple[Transcript, list[SpeakerTurn]],
    shift: int,
) -> None:
    original, turns = conversation
    shifted = Transcript(
        utterances=[u.model_copy(update={"moment": u.moment + shift}) for u in original.utterances]
    )
    moved = [
        turn.model_copy(update={"start": turn.start + shift, "end": turn.end + shift})
        for turn in turns
    ]
    before = with_speakers(original, turns)
    after = with_speakers(shifted, moved)
    assert [(u.text, u.speaker, u.duration) for u in after.utterances] == [
        (u.text, u.speaker, u.duration) for u in before.utterances
    ]
    assert [u.moment - shift for u in after.utterances] == [u.moment for u in before.utterances]


@given(st.lists(st.tuples(st.integers(0, 7), st.integers(0, 100), st.integers(1, 20)), max_size=40))
def test_the_floor_has_one_voice_at_a_time_and_is_independent_of_report_order(
    intervals: list[tuple[int, int, int]],
) -> None:
    turns = [
        SpeakerTurn(speaker=f"speaker_{voice}", start=start, end=start + duration)
        for voice, start, duration in intervals
    ]
    floor = floor_turns(turns)
    assert floor == floor_turns(list(reversed(turns)))
    assert all(earlier.end <= later.start for earlier, later in pairwise(floor))
    assert {turn.speaker for turn in floor} <= {turn.speaker for turn in turns}


@given(conversations())
def test_renaming_does_not_change_document_identity_text_or_citations(
    conversation: tuple[Transcript, list[SpeakerTurn]],
) -> None:
    original, turns = conversation
    assigned = with_speakers(original, turns)
    blocks = transcript_blocks(assigned)
    labels = voice_labels(assigned)
    before = document_of("item", "captions/1", "snapshot", "audio/mp4", blocks, labels)
    after = document_of(
        "item",
        "captions/1",
        "snapshot",
        "audio/mp4",
        blocks,
        {voice: f"Renamed {name}" for voice, name in labels.items()},
    )
    assert before.id == after.id
    assert before.blocks == after.blocks
    legacy = before.model_dump(exclude={"speakers": True, "blocks": {"__all__": {"speaker"}}})
    assert Document.model_validate(legacy).speakers == {}


@given(st.integers(0, 3), st.integers(1, 120))
def test_turn_boundaries_cut_pcm_without_losing_or_repeating_a_sample(
    offset: int,
    length: int,
) -> None:
    sound = bytes(range(256)) * (speech.SAMPLE_BYTES * speech.SAMPLE_RATE * length // 256)
    # Bytes are deliberately divided at the decoder's boundaries, independently of voices.
    slivers = [
        sound[at : at + speech.SLIVER_BYTES] for at in range(0, len(sound), speech.SLIVER_BYTES)
    ]
    seconds = len(sound) / speech.BYTES_PER_SECOND
    cut = min(seconds / 2 + offset / 10, seconds - 0.01)
    turns = [
        SpeakerTurn(speaker="speaker_0", start=0, end=cut),
        SpeakerTurn(speaker="speaker_1", start=cut, end=seconds),
    ]
    pieces = list(speech.pieces(slivers, turns))
    assert b"".join(piece.sound for piece in pieces) == sound
    assert all(
        piece.duration <= speech.PIECE_SLIVERS / speech.SLIVERS_PER_SECOND for piece in pieces
    )
    assert all(
        abs(a.moment + a.duration - b.moment) < 1 / speech.SAMPLE_RATE for a, b in pairwise(pieces)
    )
    assert any(abs(piece.moment - cut) <= 1 / speech.SAMPLE_RATE for piece in pieces)


@given(st.permutations(["Alice", "Boris", "Celia"]))
def test_names_need_unambiguous_spoken_evidence(names: list[str]) -> None:
    transcript = Transcript(
        utterances=[
            Utterance(
                text=f"I am {name}. Here is my position.",
                moment=number * 10,
                duration=10,
                speaker=f"speaker_{number}",
            )
            for number, name in enumerate(names)
        ]
    )
    recording = RecordingNames(title=" / ".join(names))
    proposed = VoiceNames(
        speakers=[
            NamedVoice(speaker=u.speaker or "speaker_0", name=name, quote=u.text)
            for u, name in zip(transcript.utterances, names, strict=True)
        ]
    )
    assert list(verified_names(transcript, recording, proposed).values()) == list(names)
    mistaken = VoiceNames(
        speakers=[
            NamedVoice(
                speaker=f"speaker_{number}",
                name=names[(number + 1) % 3],
                quote=transcript.utterances[(number + 1) % 3].text,
            )
            for number in range(3)
        ]
    )
    assert verified_names(transcript, recording, mistaken) == voice_labels(transcript)
    ambiguous = Transcript(
        utterances=[
            u.model_copy(update={"text": "An anonymous opinion."}) for u in transcript.utterances
        ]
    )
    assert verified_names(ambiguous, recording, proposed) == voice_labels(ambiguous)


def test_missing_model_configuration_keeps_numbered_speakers() -> None:
    transcript = Transcript(
        utterances=[
            Utterance(text="An opinion.", moment=0, duration=2, speaker="speaker_0"),
            Utterance(text="Another opinion.", moment=2, duration=2, speaker="speaker_1"),
        ]
    )

    def unavailable() -> LanguageModel:
        raise OpenAIError("the model's key is not configured")

    assert speakers.identify_voices(
        transcript, RecordingNames(title="Conversation"), unavailable
    ) == voice_labels(transcript)


@given(st.permutations(["Alice", "Boris", "Celia"]), st.integers(1, 20))
def test_equally_more_mentions_do_not_change_unambiguous_name_assignments(
    names: list[str],
    repeats: int,
) -> None:
    tail = " This discussion concerns Alice, Boris and Celia." * repeats + " Other context." * 20
    transcript = Transcript(
        utterances=[
            Utterance(
                text=f"I am {name}." + tail,
                moment=number * 10,
                duration=10,
                speaker=f"speaker_{number}",
            )
            for number, name in enumerate(names)
        ]
    )
    proposed = VoiceNames(
        speakers=[
            NamedVoice(speaker=f"speaker_{number}", name=name, quote=f"I am {name}.")
            for number, name in enumerate(names)
        ]
    )
    assert list(
        verified_names(transcript, RecordingNames(title=" / ".join(names)), proposed).values()
    ) == list(names)


def kept_recording(app: App) -> Document:
    transcript = Transcript(
        utterances=[
            Utterance(text="I prefer the first plan.", moment=0, duration=4, speaker="speaker_0"),
            Utterance(text="I disagree with that plan.", moment=4, duration=4, speaker="speaker_1"),
        ]
    )
    document = document_of(
        "recording",
        "captions/1",
        "snapshot",
        "audio/mp4",
        transcript_blocks(transcript),
        voice_labels(transcript),
    )
    with app.store.library("local") as library:
        now = datetime.now(UTC)
        library.keep_item(
            Item(
                id=document.item_id,
                origin=Link(url="https://recording.test"),
                added=now,
                reading=Read(title="Conversation", document=document.id, attempt=Settled()),
            )
        )
        library.keep_document(document, now)
    return document


def test_names_persist_without_moving_quotes_and_are_scoped_to_the_owner(app: App) -> None:
    document = kept_recording(app)
    path = f"/api/documents/{document.id}/speakers/speaker_0"
    response = app.client.patch(path, json={"name": "Alice"})
    assert response.status_code == 200, response.text
    renamed = app.client.get(f"/api/items/{document.item_id}/document").json()
    assert renamed["id"] == document.id
    assert renamed["blocks"] == json.loads(document.model_dump_json())["blocks"]
    with app.store.library("local") as library:
        held = library.owned_document(document.id)
    material = json.loads(numbered_blocks("Conversation", held))
    assert material["blocks"][0]["speaker"] == "Alice"
    assert material["blocks"][0]["text"] == document.blocks[0].text
    assert material["blocks"][0]["recording"]
    with as_owner(new_owner()):
        assert app.client.patch(path, json={"name": "Someone else"}).status_code == 404
    for name in ("", "   ", "x" * 121):
        assert app.client.patch(path, json={"name": name}).status_code == 422
    assert (
        app.client.patch(path.replace("speaker_0", "speaker_7"), json={"name": "X"}).status_code
        == 404
    )


@pytest.mark.parametrize("failure", ["missing", "failed", "malformed"])
def test_optional_engine_failure_keeps_the_recording_readable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    audio = AudioTrack(file=tmp_path / "sound.m4a", media_type="audio/mp4")
    audio.file.write_bytes(b"not decoded by this test")
    engine = tmp_path / "engine"
    if failure != "missing":
        engine.write_text(
            f"#!{sys.executable}\n"
            + ("raise SystemExit(2)\n" if failure == "failed" else "print('bad report')\n")
        )
        engine.chmod(0o755)
    monkeypatch.setattr(speakers, "run_on", lambda *args: subprocess.CompletedProcess([], 0))
    assert speakers.diarize(audio, engine) == []
