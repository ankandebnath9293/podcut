<div align="center">

<img src="docs/icon.png" width="128" alt="PodCut icon">

# PodCut

**A free, open-source auto-editor for multi-camera podcasts on the Mac.**<br>
Drop in every mic and camera. Get back a synced, silence-cut, camera-switched timeline you can still edit in Premiere Pro or DaVinci Resolve.

![Version](https://img.shields.io/badge/version-1.0.1-6750A4)
![Status](https://img.shields.io/badge/status-active%20development-2E7D32)
![Platform](https://img.shields.io/badge/macOS%2014%2B-Apple%20Silicon-1D1B20)
[![License: MIT](https://img.shields.io/badge/license-MIT-0B57D0)](LICENSE)

[Download](https://github.com/ankandebnath9293/podcut/releases/tag/latest) · [How it works](#how-it-works) · [Roadmap](#roadmap) · [Contributing](CONTRIBUTING.md)

</div>

![PodCut engine output: who is speaking on each mic, the silences removed, and the camera chosen](docs/timeline.svg)

## Project status

**Current version: 1.0.1 (December 2026), in active development.** PodCut works end to end today, and we are still improving it. The [roadmap](#roadmap) shows what comes next and the [changelog](CHANGELOG.md) shows what has shipped.

## Why PodCut exists

Editing a multi-camera podcast starts with hours of mechanical work: lining up every camera and mic, cutting dead air, and switching to whoever is talking.

We run a video editing agency in Dhaka, Bangladesh, and we needed to edit podcasts in Bangla. The auto-editor we tried did not handle that well, so we built our own. PodCut syncs, cuts and switches cameras from **the sound and the picture, not from a transcript**, so that part does not depend on the language being spoken.

It is made for:

- **Podcast editors** who want a strong first cut, not a locked export
- **Creators outside the English-speaking world**, whose languages are often an afterthought
- **Small teams** who can't add another subscription for every editor

## What it does

| | |
|---|---|
| **Syncs by sound** | Lines up every mic and camera, including long recordings, split camera files and clock drift. No clapperboard or timecode needed. |
| **Knows who is talking** | Reads each person's own mic, and learns how much each voice leaks into the other mics so that bleed isn't mistaken for speech. |
| **Directs the cameras** | Follows the speaker, holds shots long enough, goes wide for quick exchanges, and doesn't cut for a passing "hmm" or "yeah". |
| **Avoids bad moments** | Uses Apple Vision to steer away from a hand on the face, someone fixing a mic, looking away or leaving the frame. |
| **Cuts silences cleanly** | Places each cut at the quietest nearby point, exactly on a frame. |
| **Stays editable** | Exports a timeline (FCP7 XML) that points to your original footage. Uncertain moments get a marker for you to check. |
| **Suggests Shorts** *(optional)* | Gemini proposes clips from the final cut. You approve them, and PodCut renders 9:16 videos with SRT captions. |

There is also a **talking-head mode** for one person and one camera.

## Accuracy and testing

| Check | Result |
|---|---|
| Synthetic 3-person episode: 7 files, 6 formats, known true offsets | Every file synced within **2.5 ms** (a 60 fps frame is 16.7 ms) |
| Simulated 3-hour recording with a drifting recorder clock (100 ppm) | Stays within **0.3 ms** from start to end |
| Real 45-minute Bangla episode (v1.0.0) | Synced correctly, with 6–17 ms of remaining variation |
| Automated tests | 41 tests covering sync, cuts, camera choices, export, Shorts and crash recovery |

The end-to-end test fails if any file is more than 4 ms out, or if a clip in the exported timeline is more than 1.5 frames from where it should be. CI runs the tests on Linux and again on macOS inside the built app's own runtime.

## Install

You need a Mac with **Apple Silicon** (M1 or newer), **macOS 14+** and **16 GB of memory**. Python and ffmpeg are included.

1. Download **PodCut.zip** from the [latest release](https://github.com/ankandebnath9293/podcut/releases/tag/latest) and unzip it.
2. Drag **PodCut** into **Applications** and open it.
3. macOS will block it the first time, because the app is not notarized by Apple. Go to **System Settings → Privacy & Security**, scroll down and click **Open Anyway**.

## Use it

1. **People & Files**: add each person's mic and camera, plus any two-shot or wide cameras. You can drop a whole camera-card folder. Every camera needs its own sound, even rough sound.
2. **Sync & Trim**: check where the show starts and ends, adjust the editing rules if you like, then build the edit.
3. **Review & Export**: in Premiere Pro, choose **File → Import** and pick the XML.
4. **Shorts** (optional): add your own [Gemini API key](https://aistudio.google.com/apikey) in Settings, choose how many clips you want, and approve the ones to render.

PodCut reads what ffmpeg reads, including MP4, MOV, MKV, MXF, AVI, WAV, MP3, FLAC and AAC. If a job is interrupted, start it again and it continues from the last finished step.

> **Shorts and Gemini models:** the default is `gemini-3.8-flash`, which has a free tier. Google retires models over time, so if **Test** in **Settings → AI** reports a model error, enter a current Flash model there.

## Privacy

- **Syncing, cutting and camera choice run on your Mac.** Your footage is never uploaded or changed.
- **Only Shorts uses the internet.** It sends the final cut's audio and transcript to Google Gemini, using your own key. Google may use free-tier data to improve its products, so skip Shorts for confidential work.
- **Your key stays in the macOS Keychain.**
- PodCut has no accounts, analytics or tracking.

## How it works

```mermaid
flowchart LR
    A[Mics and cameras] --> B[Read audio and frames<br/>ffmpeg]
    B --> C[Sync by sound]
    C --> D[Detect speakers]
    B --> E[Score bad moments<br/>Apple Vision]
    D --> F[Cut silences]
    F --> G[Choose cameras]
    E --> G
    G --> H[Editable timeline<br/>Premiere / DaVinci]
    G --> I[Shorts<br/>Gemini, optional]
```

- **Sync** finds the rough offset by comparing loudness patterns over the whole recording, then refines it with GCC-PHAT, a method for measuring tiny time differences between microphones. It corrects for clock drift when the recording shows it.
- **Camera choice** is a search over the whole episode (Viterbi), not a rule applied moment by moment. It weighs who is speaking, shot length, bad moments and jump cuts together.
- **Heavy projects** are expected. Each step is saved as it finishes, and PodCut slows down when memory is low or, outside Maximum mode, when you are using the Mac.

| Folder | What is inside |
|---|---|
| [`engine/`](engine) | Python engine: sync, speech, vision, camera choice, export, Shorts, and the tests |
| [`app/`](app) | SwiftUI Mac app |
| [`scripts/`](scripts) | Builds `PodCut.app` with its own Python and ffmpeg |
| [`.github/workflows/`](.github/workflows) | Tests, app build and release |

## Run it from source

The engine also runs on Linux, without the Apple Vision checks. You need Python 3.12+ and ffmpeg.

```bash
git clone https://github.com/ankandebnath9293/podcut.git
cd podcut/engine
pip install -r requirements.txt pytest
python -m pytest -q tests
```

To edit from the command line, describe the recording in a `project.json`:

```json
{
  "name": "Episode 1",
  "people": [
    {"id": "host", "name": "Host", "mics": [{"path": "/footage/host.wav"}], "camera": ["/footage/host.mp4"]},
    {"id": "guest", "name": "Guest", "mics": [{"path": "/footage/guest.wav"}], "camera": ["/footage/guest.mp4"]}
  ],
  "angles": [
    {"id": "wide", "name": "Wide", "kind": "wide", "shows": ["host", "guest"], "files": ["/footage/wide.mp4"]}
  ],
  "export_dir": "/footage/PodCut"
}
```

```bash
python -m podcut_engine analyze project.json
python -m podcut_engine build project.json
```

To build the Mac app, run `bash scripts/build_app.sh` on an Apple Silicon Mac with Xcode and a signed-in [GitHub CLI](https://cli.github.com).

## Roadmap

**Working on now**
- [ ] Better camera choice and bad-moment detection, tuned on real footage
- [ ] In-app performance and memory checks on long, real projects

**Planned**
- [ ] Private, on-device transcripts, starting with Bangla
- [ ] Filler-word and retake removal for Bangla
- [ ] Preview inside the app, with manual shot changes
- [ ] Premiere Pro panel with true multicam sequences
- [ ] Burned-in captions with correct Bangla letterforms

Have an idea or found a problem? [Open an issue](https://github.com/ankandebnath9293/podcut/issues).

## Known limits

- Apple Silicon Macs only.
- A camera with no sound can't be synced automatically.
- Phone and screen recordings with a variable frame rate can drift by a frame. PodCut warns you when it sees one.
- The app's language menu offers Bangla, English or both. It only affects transcripts and Shorts.

## Who makes it

PodCut is created and maintained by **Ankan Debnath** at **Motion Blur Media**, a video editing agency in Dhaka, Bangladesh. We use it on our own podcast work. The code is written with [Claude Code](https://claude.com/claude-code).

## License

PodCut's source code is released under the [MIT License](LICENSE). The downloadable app also includes ffmpeg, Python and other components under their own licenses, listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
