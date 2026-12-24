# Changelog

Notable changes to PodCut. Version numbers follow [Semantic Versioning](https://semver.org).

## Unreleased

- Project documentation: new README, contributing guide, license and third-party notices.

## 1.0.0 (November 2026)

First working version.

- Syncs mics and cameras by sound, with drift correction and split camera files.
- Detects speakers from each person's own mic, and rejects bleed from the others.
- Finds the start and end of the show, and long breaks.
- Removes silences, with cuts placed at quiet points on the frame grid.
- Chooses cameras automatically, avoiding bad moments found with Apple Vision.
- Exports FCP7 XML for Premiere Pro and DaVinci Resolve, stacked or single track, with markers for moments to check.
- Suggests Shorts with Gemini; approved clips render as 9:16 MP4 with SRT and an editable XML.
- Mac app with Maximum, Balanced and Gentle performance modes, pause, and resume after an interruption.
