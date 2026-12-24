# Changelog

Notable changes to PodCut. Version numbers follow [Semantic Versioning](https://semver.org).

## 1.0.1 (December 2026)

A reliability release after a full audit of the engine and the app. Projects made with 1.0.0 need **Re-analyze** once.

**Sync and speaker detection**
- Clock drift is now measured correctly on long recordings. In simulated shows of one hour or more, 1.0.0 could end up a fraction of a second out without a warning.
- Split mic and camera files are matched to the recording that overlaps them, and a silent track can no longer become the reference.
- Loud bleed between mics no longer makes everyone count as talking.
- One camera stopping early no longer ends the suggested show.

**The edit**
- No more 1–4 frame flashes of the wrong camera beside a silence cut.
- A moment with no camera recording no longer leaves the rest of the episode on one angle.
- "Keep break" now keeps the break when silence cutting is on.
- A single word after a long break no longer brings the whole break back.

**Export**
- A stereo recorder with one person on each side exports each person's own channel. In 1.0.0 both tracks got the same side.
- A small gap between split files no longer drops the rest of that track.
- Files with the same name on different cards no longer replace each other in the Premiere-safe copies.
- Cameras with a different resolution are scaled to fit the sequence.
- The same file can be used as both a camera and that person's mic.
- MKV files with subtitle tracks export correctly, and Bangla names keep their vowel signs.

**Shorts**
- Default model is now `gemini-3.8-flash`, because Google closed the old default to new users. **Test** now checks the model as well as the key.
- Picture and sound stay together through many cuts and with cameras of different frame rates.
- After a rebuild, suggestions move with the words they belong to.
- Finished transcript parts are saved, so a rate limit does not cost the quota twice. Gemini errors now say what to do.
- Approvals clicked during a render are kept, and temporary video files are cleaned up.

**App**
- Finished jobs always land on the project that started them, even if you switched projects.
- Changing files after analysis now asks for a re-analysis instead of silently ignoring the change.
- Pause works in every step, and Stop no longer leaves ffmpeg running.
- The Mac stays awake during long jobs, the Dock shows progress, and the icon bounces when a job ends.
- Drop a folder to add all its media, and drag the finished timeline straight into Premiere.
- Exports follow the footage when it moves to another drive, and clearing the cache keeps transcripts and Shorts.
- Time labels are no longer hidden behind the timeline handles, and buttons are easier to read in dark mode.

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
