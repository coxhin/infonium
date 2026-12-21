<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
  <img src="docs/logo.svg" alt="" width="150">
</picture>

# infonium

infonium is a self-hosted app for keeping up with web articles, PDFs, podcasts and videos. It writes digests in your language and links every statement to the passage it rests on. It translates a source in its own layout, and answers questions about one source or your whole library with the same links.

## How it is meant to be used

You follow more than you can read: papers, blogs, news, podcasts and talks, much of it in another language. infonium runs on a machine of yours, and you read through it in a browser, on a computer or a phone. Its interface is in Chinese or English, chosen on the settings page.

1. Your subscriptions to blogs, news sites, podcasts and YouTube channels bring new posts into the library by themselves, and the sidebar counts what is new. If a site has no feed, [preview its list of articles](docs/reference.md#page-subscriptions) and subscribe to the page. Anything else you paste as a link or upload as a file.
2. You open a new source and choose a digest style: 快讯 or Flash (one to three sentences) to decide whether it deserves your time, 论文精读 or Paper close reading (problem, method, results, limits) for a paper, 章节速览 or Sections at a glance (section by section) for a long talk, or instructions of your own.
3. You check a statement by clicking its citation, which opens the cited sentence in the article, the lines on the PDF page, or the moment in the recording.
4. You read closely in your language: an article is translated in its own layout, a PDF on its own pages, a recording line by line as it plays, with the original beside it if you want.
5. You [ask about the source or the whole library](docs/reference.md#the-chat), check claims against cited passages and discuss your own ideas. The chat labels its analysis separately. You highlight passages and write notes that link to them.

infonium serves one person and has no login, unless accounts are turned on (`INFONIUM_ACCOUNTS=true`): then each person signs in to an account of their own, made with an invite code from the admin, and sees only their own library ([Accounts](docs/reference.md#accounts)). It listens on its own machine only, so reach it from elsewhere through an SSH tunnel or a VPN. Digests and translations are written in the reading language you choose on the settings page; until you choose one, in the one set in `.env` as `INFONIUM_LANGUAGE`, 简体中文 by default.

At your request, infonium can look for an existing Wayback capture and release a linked original if the files match byte for byte. The revision keeps its full text, pictures, highlights and notes. See [Release a saved original](docs/reference.md#release-a-saved-original).

## Requirements

Always: [uv](https://docs.astral.sh/uv/), Node.js 22 or later, [pnpm](https://pnpm.io/), and a key to an OpenAI-compatible endpoint that serves a language model. With these alone, infonium reads web articles and the feeds of blogs and news sites, and writes digests, translations and answers for them.

PDFs and recordings without captions need a local NVIDIA GPU. By default, only the language model runs outside your machine:

| Feature | Model it uses | Where it runs | GPU memory |
| --- | --- | --- | --- |
| Digests, translation, questions | language model: text in, text out | outside your machine | none |
| PDFs, scanned or not | MinerU's models: pages in, text and layout out | your machine | about 6 GB; about 10 GB for a scan of 40 pages or more |
| Recordings without captions | speech recogniser: audio in, timed text out | your machine | 5 GB |
| Who speaks in a recording (optional) | speaker engine: audio in, who speaks when out | your machine, on the CPU | none |
| Search by meaning across the library (optional) | embedding engine: text in, vectors out | your machine, on the CPU | none |

The language model receives the text of each source it digests, translates or answers about. For likely PDF collections, [automatic identification](docs/reference.md#reading-a-collection-of-independent-works) sends the contents, headings, page numbers and short excerpts as needed to Zhipu’s `glm-5.3-flash` when a GLM key is configured. It is on by default and can be turned off in Settings. Neither model receives images. Its endpoint must speak Chat Completions or the Responses API and support structured output with a JSON schema. Questions about the whole library also use tool calls. By default `gpt-6.1-terra` writes digests and answers and `gpt-6-luna` translates. With GLM's own key you can also choose GLM's models (Zhipu AI) for any of these.

The speech recogniser (Whisper large-v3) and the embedding engine (Granite Embedding 97M) start in Docker from [`engines/speech`](engines/speech/README.md) and [`engines/embedding`](engines/embedding/README.md). Both are reached through an OpenAI-compatible API, so a hosted service can stand in for either. Without the embedding engine, the library is searched by words alone. The speaker engine (NVIDIA's Nemotron-3-Diarization) is installed into [`engines/speakers`](engines/speakers/README.md) with two commands; without it, a transcript does not say who speaks.

PDFs need [MinerU](https://github.com/opendatalab/MinerU) 3.4.2, that version exactly. Recordings need FFmpeg, pages that scripts build need Google Chrome, and `rsshub://` routes need [RSSHub](engines/rsshub/README.md) in Docker. A subscription to a static web page needs none of these. [docs/reference.md](docs/reference.md#programs-it-needs) says how to install each one and how infonium finds it.

## Quick start

In a clone of this repository:

```bash
cp .env.example .env    # set OPENAI_API_KEY, and OPENAI_BASE_URL for an endpoint other than OpenAI's
make install
make dev
```

`make dev` starts infonium's API on port 8710 and its interface on 5173. Open <http://localhost:5173> and paste the address of an article. When a port is taken, run `make dev API_PORT=8720 UI_PORT=5180`. [`.env.example`](.env.example) describes every setting.

## Documentation

- [Build an HTTP connector](docs/plugins.md) with the v1 manifest and a user-authorised API.
- [docs/reference.md](docs/reference.md): what each view and control does, the programs infonium needs, its settings, how it works, its measured limits, and how to run the tests.
- [`engines/`](engines): the speech recogniser, the speaker engine, the embedding engine and RSSHub, each with a README on starting it.

## License

AGPL-3.0-or-later; see [LICENSE](LICENSE). The interface includes [KaTeX](https://katex.org/), under the MIT license, to set formulas.
