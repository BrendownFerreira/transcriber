# Cleanup is optional and set in one place

**Status:** accepted, 2026-12-23

## Context

Media and transcripts stayed until someone deleted them. That suits a person at the screen, but a service that receives files all day fills the disk. The settings could only change by environment variable, before the start.

## Decision

- Keep everything by default. Two rules, one for the media and one for the whole job, are changed on the screen or by the API, and the screen uses that same API.
- The order is environment, saved, default. An operator who sets a variable gets a value that nobody changes from the page.
- A rule that starts or changes counts from that moment, so nobody loses files by picking an option.
- `keep` and corrected text win over every rule. When the server cannot tell whether a text was corrected, it stays.
- The model leaves memory after 10 idle minutes. This changes what 1.0 did before: the next job waits for it to load.

## Alternatives

- Remove by total size: which jobs would go is hard to predict, and hard to show on a screen.
- One rule for media and text: the media takes almost all of the space and the text is what people want to keep.
- Leave it to a script of the operator: it would need to know the folder format, and could remove a file in use.

## Consequences

- There is no login, so whoever reaches the app can change the rules, as they could already delete jobs. Lock them by environment variable when the app is shared.
- The storage folder, upload limit and host names stay in the environment only, because changing them from a page could expose or lose data.
- Only the model weights leave memory. The libraries stay loaded; with `base` on Windows, about 90 of 640 MB came back.
- Downloaded models may be shared with other programs, so they are removed only by hand and one at a time.
