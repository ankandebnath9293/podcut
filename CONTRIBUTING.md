# Contributing to PodCut

Bug reports, ideas and code are all welcome.

## Report a problem

[Open an issue](https://github.com/ankandebnath9293/podcut/issues) with:

- your Mac model, macOS version and PodCut version
- how many people, mics and cameras were in the project, and their file formats
- what you expected and what happened, including the error text the app shows

Please don't attach private or client footage. A short clip you are free to share is enough.

## Change the code

1. Fork the repository and create a branch.
2. Install Python 3.12+ and ffmpeg, then run the tests:

   ```bash
   cd engine
   pip install -r requirements.txt pytest
   python -m pytest -q tests
   ```

3. Make the smallest change that solves the problem, and add a test for new logic. The tests build a synthetic podcast with known offsets, so you don't need real footage.
4. Open a pull request that says what changed and why.

The Mac app can only be built on an Apple Silicon Mac, with `bash scripts/build_app.sh`.

## Rules that keep edits safe

- Never copy over, change or delete the user's footage.
- Write a file under a temporary name first, and rename it once it is complete.
- Every failure must reach the user as a readable message that names the file and says what to do.
- An event at master time `T` sits at `t = T - (offset + drift * T)` in a source file. Cached audio uses `audio_sync`; export, vision and rendering use `sync`.
- Don't trade cut accuracy for speed.

By contributing, you agree that your work is released under the [MIT License](LICENSE).
