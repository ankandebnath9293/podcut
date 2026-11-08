# PodCut — project guide for Claude

Motion Blur Media's in-house podcast auto-editor for macOS (an Autopod replacement that works with Bangla and any language). Used on paid client podcasts, so cut accuracy and stability matter more than speed of shipping.

## What it does
Each person's mic + their solo camera, plus shared angles (two-shot / wide) go in. PodCut syncs everything by sound, finds the real show start/end, detects who speaks when, removes silences, picks camera angles the way podcast editors do (avoiding bad moments like a hand on the face, fixing the mic, looking away), and exports an FCP7 XML for Premiere Pro / DaVinci. Optional Shorts: Gemini reads the final-cut transcript, suggests clips (valuable / viral / both), the editor approves, PodCut renders 9:16 MP4s cropped on the speaker + SRT + editable XML.

## Users and machines
- Editors at Motion Blur (Ankan, Tahsan). Mac only, Apple Silicon, 16 GB RAM minimum: MacBook Air M4, Mac mini M4, MacBook Pro M1 Pro. If it runs well on an M1 with 16 GB it runs everywhere.
- Footage is professional and large (up to ~550 GB per project, on external SSDs), any format: MP4, MOV, MKV, MXF, AVI, MTS, WAV, MP3, FLAC, AAC…
- Each editor uses their own free Gemini key (Google AI Studio), stored in the macOS Keychain. No paid AI APIs.

## Layout
- `engine/podcut_engine/` Python engine, run as `python -m podcut_engine <cmd>`. Prints JSON lines on stdout: `{"event": "stage"|"progress"|"warning"|"done"|"error", ...}`.
  - `media.py` ffprobe/ffmpeg wrappers (one read per file: 16 kHz mono f32 audio + small RGB frames), `audio_shift` per file, Premiere-safe rewraps.
  - `sync.py` coarse envelope cross-correlation + GCC-PHAT refinement + drift fit (t-stat gated). Mics are preferred as fine-sync anchors.
  - `speech.py` per-mic voice activity with learned pairwise bleed, voicing check, show range and break detection.
  - `vision.py` Apple Vision (faces, yaw/pitch, capture quality, hand pose) via pyobjc + motion; `person_badness()` scores bad moments.
  - `director.py` Viterbi shot director (min-shot state, backchannel filter, cut lead, jump-cut bonus, wide resets, open on wide).
  - `cuts.py` silence removal snapped to the quietest 10 ms and the frame grid; output↔master time maps.
  - `export_xml.py` xmeml v4 (stacked or single track), markers, split-file parts, constant scale / punch-in.
  - `shorts.py` + `gemini.py` transcript (Gemini File API), suggestions, approvals, render with ffmpeg (h264_videotoolbox).
  - `governor.py` performance modes max / balanced / gentle with memory and CPU back-off, Pause via a `PAUSE` file in the cache dir.
  - `project.py` stages and caching; `__main__.py` CLI and SIGTERM handling (kills child ffmpeg).
- `app/` SwiftUI app (Swift Package, macOS 14+, Swift 5 language mode). Screens: People & Files → Sync & Trim → Review & Export → Shorts, plus Settings (AI, Performance, Editing, Storage).
- `scripts/build_app.sh` builds `PodCut.app`: Swift binary + python-build-standalone 3.12 + numpy/psutil/pyobjc + static ffmpeg/ffprobe (martin-riedl.de) + ad-hoc signing.
- `.github/workflows/build.yml` Linux engine tests → macOS build + tests on the shipping runtime + launch smoke test → `publish.yml` puts `PodCut.zip` on the single `latest` release.

## Commands
- Engine tests (fast, run before every push): `cd engine && python -m pytest -q tests` (needs ffmpeg, numpy, psutil, pytest).
- Single engine run: `python -m podcut_engine analyze project.json`, then `build`, `transcribe`, `shorts-suggest --type both --count 5`, `shorts-render --ids 1,3`, `probe <files>`, `selftest`, `gemini-test` (key in `PODCUT_GEMINI_KEY`).
- App build: macOS only, via CI (`scripts/build_app.sh`). There is no Swift toolchain in the Linux sandbox.

## Key conventions (don't break these)
- Sync convention: an event at master time T is at local time `t = T - (offset + drift*T)` in a source. The analysis stores picture-timeline syncs (`sync`) and audio-sample syncs (`audio_sync`); cached audio must be read with `audio_sync`, XML/vision/render use `sync`. `audio_shift` (audio start minus video start) fixes MKV AAC priming and late-audio cameras.
- Every stage writes atomically into the cache (`~/Library/Caches/PodCut/<project id>`) keyed by its inputs, so crashes/sleep/unplugged drives resume. Never write partial files under their final name.
- Footage is never copied or modified. Exports go next to the footage by default (`<footage folder>/PodCut/<name>/`).
- Every engine failure must reach the app as a readable `error` event naming the file and what to do.
- Project JSON (written by the app) is the engine's input; schema is in the `project.py` docstring. App decodes engine output with snake_case → camelCase.
- Swift: use `elementBinding()` for array element bindings (safe on delete), `CameraAngle` (not `Angle`, clashes with SwiftUI), `AppSettings` uses an explicit `ObservationRegistrar` (no `didSet` on `@Observable`). Keep colour ternaries typed (`Color.secondary`, not `.secondary`).

## Working rules
- Ponytail at the lite level on all coding work: smallest complete change, reuse what exists, no unrequested abstractions; mention it in the reply.
- Small features that clearly improve quality are welcome; name each one so Ankan can say no.
- Always test fully before handing over: engine tests locally, then one CI run. New logic gets a test (see `engine/tests/`: synthetic podcasts with known offsets, drift, split files, mixed formats; fake Gemini server for Shorts).
- macOS CI minutes are limited (private repo, 10x multiplier): batch changes into one push, put `[skip ci]` in commit messages that only touch docs, cancel redundant runs, keep artifacts at 1-day retention and delete them after download. Only one release asset (`latest`) is kept.
- Design taste: Material 3 Expressive feel, dark mode must look good, editor-friendly, no glitches.

## Status and next steps
- v1.0 shipped (Nov 2026): first real 45-min Bangla episode synced correctly (residuals 6–17 ms; AI-enhanced MP3s match slightly less exactly than raw audio).
- Next: tune angle choice and bad-moment detection from real-footage feedback; fix the timeline end label hidden behind the drag handle.
- Then: local private transcript (Bangla Whisper large + word aligner, MLX) with on-demand model downloads and a Models section in Settings; Bangla filler and retake removal with a local 8–12B LLM; in-app preview and shot override; Premiere UXP panel with true multicam sequences; optional Premiere proxies; captions burned with correct Bangla conjuncts.
