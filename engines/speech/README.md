# The speech recogniser

infonium turns a recording into text through a recogniser that it reaches over HTTP. This folder runs one on your own machine: [speaches](https://github.com/speaches-ai/speaches) serving Whisper large-v3 behind OpenAI's transcription API.

You need Docker with the NVIDIA Container Toolkit, and a GPU with 5 GB of memory free.

```bash
docker compose up -d
docker compose exec recogniser curl -fsS -X POST http://localhost:8000/v1/models/Systran/faster-whisper-large-v3
```

The first command starts the recogniser at <http://127.0.0.1:8750/v1>, where infonium looks for it. The second fetches the weights, 2.9 GB, once. They are kept in a Docker volume.

To use another GPU or another port, name them: `SPEECH_GPU=1 SPEECH_PORT=8760 docker compose up -d`. A port other than 8750 goes into `INFONIUM_SPEECH_BASE_URL` too.

`docker compose down` stops the recogniser and keeps the weights. `docker compose down --volumes` removes them as well.

## On demand

When switching from the standalone container, first run `docker compose stop recogniser` from this directory. From the repository root, run the supervisor as a user who can run Docker. Download the weights once before serving the first transcription. The preparation command uses a temporary CPU-only container and keeps the weights on disk:

```bash
uv run infonium-speech --socket "${XDG_RUNTIME_DIR:?}/infonium-speech.sock" --download-model Systran/faster-whisper-large-v3
uv run infonium-speech --socket "${XDG_RUNTIME_DIR:?}/infonium-speech.sock"
```

If the download stalls, prefix the preparation command with `HF_HUB_DISABLE_XET=1` to use Hugging Face's HTTP downloader.

Set `INFONIUM_SPEECH_SOCKET` in infonium's `.env` to the full path to that socket and start infonium. Use the same `SPEECH_PORT` for the supervisor and `INFONIUM_SPEECH_BASE_URL` for infonium if you change the port from 8750. The supervisor starts its own container when infonium begins transcribing. It keeps the container through all the pieces of a recording and through concurrent transcriptions. It stops the container 60 seconds after the last transcription finishes. Set `--idle-seconds` to change the delay.

The supervisor uses the registered `nvidia` container runtime and the GPU selected by `SPEECH_GPU`. Whisper loads its model when it receives audio. The container stops if the supervisor exits unexpectedly, too. Start the supervisor again at the same socket path to take new requests. The model files stay in the Docker volume shared with the manual Compose configuration. Put the control socket on a local filesystem on the Docker host so the container can observe the supervisor's lock. To share the socket between service accounts, put it in a directory with a shared group and the setgid bit. The socket allows its owner and group to request a transcription session.

On normal shutdown the supervisor lets active recordings finish for up to 10 seconds, then closes any remaining sessions and stops the recogniser. A Docker start or stop already in progress has its own timeout.

## A faster model

Whisper large-v3-turbo is almost twice as fast, and less accurate in Chinese. Fetch `deepdml/faster-whisper-large-v3-turbo-ct2` (1.6 GB) the same way and set `INFONIUM_SPEECH_MODEL` to that name.

## Another recogniser

infonium sends a recording in pieces of at most 16 seconds to `POST /v1/audio/transcriptions`, asks for `response_format=verbose_json` with segment times, and takes each segment as one utterance. Any endpoint that answers this will do: set `INFONIUM_SPEECH_BASE_URL`, `INFONIUM_SPEECH_API_KEY` and `INFONIUM_SPEECH_MODEL` to it.

Of each segment infonium reads `text`, `start`, `end`, `no_speech_prob` and `avg_logprob`, so the endpoint has to give all five. An endpoint that does not leave out silence itself may hear words in it.

## Licences

speaches is MIT-licensed, and so are the weights `Systran/faster-whisper-large-v3` and `deepdml/faster-whisper-large-v3-turbo-ct2`, which are conversions of OpenAI's Whisper models. The recogniser is a separate program; its licence does not extend to infonium.
