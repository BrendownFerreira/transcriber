# faster-whisper is the default engine; openai-whisper is optional

**Status:** accepted, 2026-12-21

## Context

Both engines were installed and `openai-whisper` ran first. It needs PyTorch and reports no progress. Measured in the same Windows environment: `torch` takes 4,499 MB on disk, `ctranslate2` (the faster-whisper runtime) 61 MB. On an RTX 3060 with the `base` model and 60 s of speech, both engines took a similar time, so speed is not the reason.

## Decision

Install `faster-whisper` by default. Offer `openai-whisper` as the `openai` extra, selected with `ENGINE=openai`. There is no silent fallback between them: a failing engine reports its own error.

## Alternatives

- Only faster-whisper: simplest, but removes a choice existing users have.
- Keep both by default: every user pays for PyTorch.

## Consequences

Install shrinks by more than 4 GB and progress follows the audio. Two engines stay behind one small interface and the optional one is tested with a stand-in. NVIDIA users need the CUDA libraries that PyTorch used to bring; the `gpu` extra covers them.
