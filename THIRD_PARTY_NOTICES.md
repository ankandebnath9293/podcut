# Third-party notices

PodCut's own source code is under the [MIT License](LICENSE). The downloadable app (`PodCut.zip`) also contains the components below, which keep their own licenses. None of them are stored in this repository; `scripts/build_app.sh` downloads them when the app is built.

| Component | Used for | License | Source |
|---|---|---|---|
| FFmpeg (`ffmpeg`, `ffprobe`) | Reading media and rendering Shorts | GPL v3 or later, as built | [ffmpeg.org](https://ffmpeg.org/download.html), build by [martin-riedl.de](https://ffmpeg.martin-riedl.de) |
| CPython 3.12 | Running the engine | PSF License | [python-build-standalone](https://github.com/astral-sh/python-build-standalone) |
| NumPy | Signal processing | BSD 3-Clause | [numpy.org](https://numpy.org) |
| psutil | Memory and CPU checks | BSD 3-Clause | [psutil](https://github.com/giampaolo/psutil) |
| PyObjC (core, Cocoa, Quartz, Vision) | Access to Apple Vision | MIT | [pyobjc](https://github.com/ronaldoussoren/pyobjc) |

FFmpeg is built with `--enable-gpl --enable-version3` and includes libraries such as x264 and x265. PodCut runs it as a separate program and does not link to it. Run the bundled `ffmpeg -version` to see its exact version and build options.

Adobe Premiere Pro, DaVinci Resolve, Apple Vision and Google Gemini are trademarks of their owners. PodCut is an independent project and is not affiliated with or endorsed by them.
