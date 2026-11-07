# PodCut

Motion Blur Media's in-house podcast auto-editor for macOS (Apple Silicon, 16 GB+).

- **People-first input**: each person's mic + solo camera, plus shared two-shot / wide angles. Any format ffmpeg reads (MP4, MOV, MKV, MXF, AVI, WAV, MP3, FLAC, AAC, …), split camera files joined automatically.
- **Sync by sound** with drift correction; finds the real show start/end and long breaks.
- **Speaker detection** per mic with bleed rejection; ignores "hmm/yeah" backchannels.
- **Shot director** following podcast editing conventions; avoids bad moments (hand on face, fixing the mic, looking away, out of frame) using Apple Vision.
- **Precise silence cuts** snapped to the quietest point and the frame grid.
- **Premiere Pro / DaVinci export** as FCP7 XML (stacked angles or single track), markers for anything to check.
- **Shorts**: Gemini (free AI Studio key) reads the transcript of the final cut, suggests Most valuable / Most viral / Both, you approve, it renders 9:16 MP4s cropped on the speaker + SRT + editable XML.

## Layout
- `engine/` Python engine (`python -m podcut_engine …`, JSON-line events). Tests: `cd engine && python -m pytest tests`.
- `app/` SwiftUI app (Swift Package).
- `scripts/build_app.sh` builds `PodCut.app` with bundled Python, ffmpeg and ffprobe.
- `.github/workflows/build.yml` tests the engine on Linux and macOS, builds and smoke-tests the app.
