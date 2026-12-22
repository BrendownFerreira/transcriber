# A single Windows program, rebuilt on every commit to main

**Status:** accepted, 2026-12-22

## Context

Most creators do not have Python, and a terminal is where they give up. YouTube links also need Deno or Node, which is one more thing to install.

## Decision

PyInstaller packs the app, Python and Deno into one `Transcriber.exe`. Every commit on `main` rebuilds it, uses it to transcribe a sound and, once all tests pass, replaces the file in the `latest-build` pre-release, so its download address never changes. Version tags attach the same program to their release.

## Alternatives

- A folder in a `.zip`: starts faster, but has to be extracted first and is easy to break.
- An installer: more to build and maintain, with the same warning while it is unsigned.
- Workflow artifacts only: they expire, and downloading them needs a GitHub account.

## Consequences

- It is not signed, so Windows shows a warning. A code signing certificate would remove it.
- It unpacks itself on every start, which adds some seconds.
- It leaves out the CUDA libraries, about 2 GB, so it runs on the CPU. NVIDIA users install with pip.
- `latest-build` can hold a bug that a numbered release does not.
