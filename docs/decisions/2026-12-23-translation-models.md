# Two translation models, one sentence at a time

**Status:** accepted, 2026-12-23

## Context

Whisper translates only to English, and the original text is lost. People asked for other languages, first of all subtitles in Brazilian Portuguese. The app runs on the user's computer, so the model must be free to use, small enough to download and able to run without a graphics card.

Four models translated five real recordings: English and Spanish to Portuguese, and Portuguese to English. The maintainer read the results side by side. Times are for 87 seconds of speech on a busy desktop processor.

| Model | License | Download | Time | Memory | Reading |
|---|---|---|---|---|---|
| OPUS-MT big, English to Portuguese | CC BY 4.0 | 0.2 GB | 3 s | 0.4 GB | Good Brazilian Portuguese, few slips. Only this pair |
| M2M100 1.2B | MIT | 1.3 GB | 19 s | 1.6 GB | Serious errors, some in names |
| MADLAD-400 3B | Apache 2.0 | 2.8 GB | 37 s | 3.7 GB | Faithful, many languages. Its Portuguese is partly European |
| Hy-MT3 1.8B | Apache 2.0 | 1.9 GB | 58 s | 2.3 GB | The most natural, with a wrong number. Needs another engine |

NLLB was left out because its license forbids commercial use.

## Decision

- OPUS-MT translates English to Portuguese. MADLAD-400 does every other pair. Each one downloads the first time it is needed, so nobody pays for a model they do not use.
- Both run on CTranslate2, which faster-whisper already brings. The only new dependency is `sentencepiece`.
- The text goes to the model one whole sentence at a time. Caption by caption, the cuts give wrong agreement; several sentences at once, the models drop or invent text.
- The translation has its own captions, cut to two subtitle lines, which begin and end at words of the original. They do not match the original captions one to one.
- The original always stays. A translation that fails or is cancelled leaves a completed job with the original text.
- The files come from accounts of other people, so the revision is fixed in the code.
- "English" on the first page still uses Whisper alone, which downloads nothing more. A finished text is translated to English by MADLAD.

## Alternatives

- One model for everything: MADLAD alone would make the most common case ten times slower and its Portuguese less Brazilian.
- Hy-MT3 with llama.cpp: a second engine to build and package for each system.
- A paid cloud service: the text would leave the computer.

## Consequences

- Only the pairs in the test were read by a person. MADLAD offers about 95 more languages, with unknown quality.
- Errors of the transcription pass to the translation, so the text should be corrected first. The app marks a translation as outdated when the original changes.
- Thai, Lao, Khmer and Burmese are written without spaces, so their captions are not cut and can be long.
- An abbreviation such as "Dr." ends a sentence too early.
- On disk, a job that is being translated is `completed`: a version without translations opens it normally.
