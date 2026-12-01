import argparse
import json
import os
import stat
import sys
import wave
from pathlib import Path
from threading import Thread

import numpy as np
import torch
from transformers import AutoModelForAudioFrameClassification, AutoProcessor

WEIGHTS = Path(__file__).parent / "weights"
SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2
THREADS = 8
MIN_SAMPLES = 400


def end_when_abandoned() -> None:
    # infonium holds the other end of the standard input open and writes nothing to it. When that
    # end closes, infonium is gone, and nobody waits for the report.
    os.read(sys.stdin.fileno(), 1)
    os._exit(1)


def diarize(file: Path) -> list[dict[str, str | float]]:
    torch.set_num_threads(THREADS)
    processor = AutoProcessor.from_pretrained(WEIGHTS, local_files_only=True)
    model = AutoModelForAudioFrameClassification.from_pretrained(
        WEIGHTS, local_files_only=True, dtype=torch.float32
    ).eval()
    # NVIDIA's offline-quality streaming configuration; the cache carries voice identity
    # between chunks, while the waveform is never held whole.
    processor.streaming_modes = {**processor.streaming_modes, "offline": (340, 40)}
    processor.set_streaming_mode("offline")
    model.config.streaming_config.fifo_length = 40
    model.config.streaming_config.speaker_cache_update_period = 300
    cache, logits = None, []
    first, frame, start = True, 0, 0
    with wave.open(str(file), "rb") as sound, torch.inference_mode():
        if (sound.getnchannels(), sound.getsampwidth(), sound.getframerate()) != (
            1,
            SAMPLE_WIDTH,
            SAMPLE_RATE,
        ):
            raise ValueError("give a mono 16 kHz, 16-bit PCM WAV file")
        length = sound.getnframes()
        while True:
            size = (
                processor.num_samples_first_audio_chunk
                if first
                else processor.num_samples_per_audio_chunk
            )
            sound.setpos(max(start, 0))
            audio = (
                np.frombuffer(
                    sound.readframes(max(0, min(start + size, length) - max(start, 0))), dtype="<i2"
                ).astype(np.float32)
                / 32768
            )
            last = start + size >= length
            if len(audio) < MIN_SAMPLES:
                break
            inputs = processor(
                audio,
                sampling_rate=SAMPLE_RATE,
                is_streaming=True,
                is_first_audio_chunk=first,
                is_last_audio_chunk=last,
            )
            outputs = model(**inputs, speaker_cache=cache)
            logits.append(outputs.logits.float().cpu())
            cache = outputs.speaker_cache
            if last:
                break
            first = False
            frame += processor.num_mel_frames_per_step
            start = processor.audio_chunk_start(frame)
    if not logits:
        return []
    return [
        {
            "speaker": f"speaker_{segment['Speaker']}",
            "start": segment["Start"],
            "end": min(segment["End"], length / SAMPLE_RATE),
        }
        for segment in processor.extract_speaker_dict(torch.cat(logits, dim=1))[0]
        if segment["End"] > segment["Start"] and segment["Start"] < length / SAMPLE_RATE
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Identify who speaks when, using local weights.")
    parser.add_argument("wav", type=Path)
    arguments = parser.parse_args()
    if stat.S_ISFIFO(os.fstat(sys.stdin.fileno()).st_mode):
        Thread(target=end_when_abandoned, daemon=True).start()
    json.dump({"turns": diarize(arguments.wav)}, sys.stdout)
