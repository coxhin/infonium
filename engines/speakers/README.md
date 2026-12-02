# The speaker engine

infonium tells who speaks when in a recording through a program that it starts on the recording's sound. This folder holds one for your own machine, on the CPU: NVIDIA's [Nemotron-3-Diarization](https://huggingface.co/nvidia/Nemotron-3-Diarization), which tells up to eight voices apart. It is started for each recording, ends with it, and keeps nothing of a voice.

You need [uv](https://docs.astral.sh/uv/). No GPU is used.

From the repository's folder, install the engine and fetch its weights:

```bash
uv sync --locked --project engines/speakers
engines/speakers/.venv/bin/python engines/speakers/download.py
```

The first command makes an environment of the engine's own, with PyTorch for the CPU. The second fetches the weights, 0.4 GB, once, at a pinned revision and without a token, and keeps them in `engines/speakers/weights`. From then on the engine needs no network. It computes on 8 processors, takes about 40 seconds for an hour of sound, and holds 1 GB of memory while it does.

infonium started from the repository's folder finds the engine by itself, at `engines/speakers/run`. Started from another folder, it needs the whole path in `INFONIUM_SPEAKER_ENGINE`. Without the engine, recordings are read without their speakers, and one read so gets them when it is read again (重新读取) once the engine is there.

## Another engine

Any program that answers as follows will do: set `INFONIUM_SPEAKER_ENGINE` to its path.

Started without an argument, it says within 10 seconds whether it can hear recordings: with the status 0 that it can, with any other that it cannot.

Started with one argument, the path of a WAV file of one channel, 16,000 samples a second and 16 bits a sample, it writes when each voice speaks to its standard output, as JSON, and ends with the status 0:

```json
{"turns": [{"speaker": "speaker_0", "start": 0.0, "end": 4.2}, {"speaker": "speaker_1", "start": 3.9, "end": 9.0}]}
```

A voice is one of `speaker_0` to `speaker_7`. Times are in seconds from the start of the file, and a turn ends after it starts. Turns may come in any order, and those of different voices may overlap.

It is given `PATH`, the number of threads to compute with (`OMP_NUM_THREADS`, `MKL_NUM_THREADS` and `OPENBLAS_NUM_THREADS`, each 8) and `HF_HUB_OFFLINE=1`, and nothing else of infonium's environment. It leads a session of its own, so a signal to infonium's process group does not reach it. Its standard input is a pipe that infonium holds open and writes nothing to: when it closes, infonium is gone, and the engine ends by itself, as the one here does. infonium ends a run after 30 minutes, with the session it leads.

Where a run ends with another status, crashes, is ended after its 30 minutes or writes anything else, the recording is read without its speakers, and infonium's log says why: of a run that ended with another status, by the last line it wrote to its standard error. Where a run is stopped by a signal that is sent to it, by somebody or by the system where memory runs out, the reading fails.

The WAV file lies in the work folder beside the library, and takes 115 MB for an hour of sound. It goes when the run ends.

What infonium makes of the turns and how it finds the names of the speakers is told under [How it works](../../docs/reference.md#how-it-works), and what comes out of it under [Limits](../../docs/reference.md#recordings).

## Licences

The weights are licensed under [OpenMDW-1.1](https://openmdw.ai/license/1-1/). The engine is a separate program; its licence does not extend to infonium.
