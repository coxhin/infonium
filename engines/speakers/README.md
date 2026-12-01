# Speakers in recordings

This optional engine runs NVIDIA's [Nemotron-3-Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization) on the CPU to identify who speaks when, for up to eight voices. Each recording is processed in a separate program that exits afterwards. It keeps no voiceprints across recordings. The model's [offline streaming configuration](https://huggingface.co/docs/transformers/en/model_doc/nemotron3_diarization) carries voice identities between chunks without holding the waveform whole.

From the repository root, install the engine and download its public weights:

```sh
uv sync --locked --project engines/speakers
engines/speakers/.venv/bin/python engines/speakers/download.py
```

The engine uses a separate environment, CPU PyTorch and a pinned Transformers version. The lockfile pins its dependencies; the download script pins the model revision. About 400 MB of weights are stored under `engines/speakers/weights`, outside Git. Once downloaded, inference is local and needs no token or network connection.

When started from the repository root, infonium finds `engines/speakers/run` by default. From another working directory, set `INFONIUM_SPEAKER_ENGINE` to its absolute path. An alternative engine takes a mono, 16 kHz, 16-bit PCM WAV file as its one argument and writes this JSON to standard output, with diagnostics on standard error:

```json
{"turns": [{"speaker": "speaker_0", "start": 0.0, "end": 4.2}, {"speaker": "speaker_1", "start": 4.2, "end": 9.0}]}
```

Speaker ids run from `speaker_0` through `speaker_7`. Times are finite, nonnegative seconds; each end is greater than its start. Turns may overlap and arrive in any order. infonium resolves overlapping voices and attaches the resulting labels to captions. With no captions it also cuts recognition requests at speaker changes, while keeping every sample of the recording.

The configured translation model is asked once to identify names from the title, channel, description and transcript excerpts. A name is accepted only when the quoted evidence exists and a separate check of introductions and addresses resolves the assignment unambiguously. Otherwise the label stays `说话人 N`. The reader can change names under **说话人 · 修改名字**. Changes apply throughout that document and to future summaries and answers; existing summaries and answers retain what they originally said. Names do not alter document ids, text offsets, citations or translations.

If the engine is absent, fails, times out or returns an invalid report, import continues with ordinary captions or recognition. The log records the failure, and summaries and answers are instructed not to name an unlabelled voice. A failed name lookup keeps the numbered labels. Existing recordings acquire labels when **重新读取** is requested.

The model distinguishes voices, not real identities. Interruptions and short overlapping replies can be assigned to the person holding the floor, and names may remain unresolved. The model is licensed under [OpenMDW-1.1](https://openmdw.ai/license/1-1/).
