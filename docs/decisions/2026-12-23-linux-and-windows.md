# Linux and Windows are the supported systems

**Status:** accepted, 2026-12-23

## Context

The tests also ran on macOS, but nobody on the project has a Mac to reproduce a problem or see the screens. On the night of 2026-12-22, GitHub had no macOS machine free, cancelled those jobs on three runs in a row, and the finished Windows program was not published.

## Decision

Support Linux and Windows, with Linux first because servers and the container use it. The tests run on both, and a program is published when they pass. There is no build, test or promise for macOS.

## Alternatives

- Test macOS without blocking the release: a failure there would be reported and nobody could investigate it.
- Keep it required: publishing depends on machines that may not be available.

## Consequences

- Nothing blocks an install on macOS, and the marker that skips the NVIDIA libraries there stays. A problem that only happens on a Mac may not be fixed.
- Supporting it again takes someone with a Mac to maintain it, and the system back in the test matrix.
