# Languages in scanned PDFs

A usable text layer and a scanned page take different paths through MinerU. The measurements below cover the reader's output from pages read as images by MinerU 3.4.2 with the hybrid backend. A sample has one page in one typeface. These figures describe those pages only.

| Language and layout | PDF | Reference characters | Edits | Character error rate |
| --- | --- | ---: | ---: | ---: |
| English, horizontal prose with prices, a table and code | marks_scan | 733 | 2 | 0.27% |
| Japanese, vertical prose and heading | vertical_scan | 220 | 0 | 0.00% |

The two English edits transpose the dollar sign and closing quote in a shell pattern. Spaces and line breaks are discarded, so the scores do not measure word spacing or table geometry. The score includes punctuation and case. Each reference was transcribed from the rendered page and checked against the corresponding digital PDF. Both pages were drawn for this project and given synthetic scan noise.

## Repeating the measurement

Run these commands from the repository root.

```sh
uv run python scripts/scan_languages.py
uv run python scripts/scan_languages.py --engine /path/to/mineru
```

The first command scores the stored infonium readings from the archived MinerU run last checked on 2026-11-21. The second runs the configured executable through the same PDF extraction path as a new import, in a fresh temporary directory for each PDF. It requires the matching MinerU installation, model weights and a working GPU. Each JSON line identifies the sample and whether the reading came from the archive or a live run. The scores above were reproduced from the archive on 2026-12-11.

The scans are under `tests/fixtures/pdf/samples/`, the archived readings under `tests/fixtures/pdf/readings/`, and the human-checked transcripts under `tests/fixtures/scan_languages/`. The evaluator applies NFC, removes whitespace and counts insertions, deletions and substitutions by Unicode code point. It divides that edit distance by the reference length. A long hallucinated passage can score over 100% error.

To add a language or layout, provide a shareable scan and a checked transcript in reading order, register the pair in the evaluator, then run the live measurement. Record the sample, engine version, layout, character count and observed errors before adding a row. An engine upgrade calls for rerunning every pair.

## Earlier observations

A separate set of synthetic scans was read once on 2026-11-16. Its original page/transcript pairs are outside this repository. The recorded character accuracy gives a starting point for collecting reproducible cases.

| Observation | Languages |
| --- | --- |
| All body characters matched | English, simplified Chinese, Japanese (horizontal and vertical), French, Spanish, German, Finnish, Polish, Turkish, Russian, Mongolian (Cyrillic), Greek |
| Some errors | Vietnamese 99.1%, Bengali 99.0%, traditional Chinese 98.7%, Hindi 98.5%, Korean 96.8%, Thai 96.7%, Tibetan 96.2%, Arabic 96.0%, Tamil 93.4% |
| Output contained invented passages | Hebrew, Georgian, Armenian, Amharic, Khmer |

The earlier samples used only a few lines in most languages. The Arabic reading reversed the two parts of a time, and drop capitals caused errors in English and Chinese. Real paper, handwriting and mixed-script layouts need separate evidence. Imports accept languages outside the list.
