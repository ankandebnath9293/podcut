"""CLI used by the Mac app. Every command prints JSON lines on stdout:
{"event": "stage"|"progress"|"warning"|"done"|"error", ...}. The Gemini key comes from PODCUT_GEMINI_KEY."""
import argparse
import json
import os
import signal
import sys
import traceback


def emit(event, **kw):
    sys.stdout.write(json.dumps({"event": event, **kw}, ensure_ascii=False, default=str) + "\n")
    sys.stdout.flush()


def _on_term(signum, frame):
    """App pressed Stop or quit: don't leave ffmpeg running on the drive."""
    from . import media
    kids = list(media.ACTIVE)
    try:
        import psutil
        kids += psutil.Process().children(recursive=True)
    except Exception:
        pass
    for p in kids:
        try:
            p.kill()
        except Exception:
            pass
    emit("error", message="Stopped.", fatal=True)
    os._exit(143)


def main(argv=None):
    signal.signal(signal.SIGTERM, _on_term)
    ap = argparse.ArgumentParser(prog="podcut-engine")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("paths", nargs="+")
    for name in ("analyze", "build", "transcribe"):
        sub.add_parser(name).add_argument("project")
    p = sub.add_parser("shorts-suggest")
    p.add_argument("project")
    p.add_argument("--type", choices=["valuable", "viral", "both"], default="both")
    p.add_argument("--count", type=int, default=5)
    p = sub.add_parser("shorts-status")
    p.add_argument("project")
    p.add_argument("--decisions", required=True, help='JSON like {"3": "approved", "4": "rejected"}')
    p = sub.add_parser("shorts-render")
    p.add_argument("project")
    p.add_argument("--ids", required=True, help="comma-separated short numbers")
    sub.add_parser("gemini-test")
    sub.add_parser("selftest")
    sub.add_parser("version")
    a = ap.parse_args(argv)

    try:
        if a.cmd == "version":
            from .project import ENGINE_VERSION
            from . import vision
            emit("done", version=ENGINE_VERSION, vision=vision.HAVE_VISION)
        elif a.cmd == "probe":
            from . import media
            out = []
            for path in a.paths:
                try:
                    info = media.probe(path)
                    info["premiere_unsafe"] = media.premiere_unsafe(info)
                    out.append(info)
                except Exception as e:  # one bad file must not hide the others
                    out.append({"path": path, "error": str(e)})
            emit("done", files=out)
        elif a.cmd == "gemini-test":
            from .gemini import Gemini
            Gemini(os.environ.get("PODCUT_GEMINI_KEY"), os.environ.get("PODCUT_GEMINI_MODEL")).test()
            emit("done", ok=True)
        elif a.cmd == "selftest":
            from . import media, vision
            media.tool("ffmpeg")
            media.tool("ffprobe")
            import numpy  # noqa: F401
            emit("done", ok=True, vision=vision.HAVE_VISION)
        else:
            from .project import Job
            job = Job(a.project, emit)
            if a.cmd == "analyze":
                job.analyze()
            elif a.cmd == "build":
                job.build()
            else:
                from .shorts import Shorts
                lang = job.p.get("language", "Bangla")
                sh = Shorts(job, os.environ.get("PODCUT_GEMINI_KEY"), os.environ.get("PODCUT_GEMINI_MODEL"))
                if a.cmd == "transcribe":
                    sh.transcribe(lang)
                    emit("done", stage="transcribe", result=job._file("transcript.json"))
                elif a.cmd == "shorts-suggest":
                    sh.suggest(a.type, max(1, min(30, a.count)), lang)
                elif a.cmd == "shorts-status":
                    sh.set_status(json.loads(a.decisions))
                    emit("done", stage="shorts_status", result=job._file("shorts.json"))
                elif a.cmd == "shorts-render":
                    sh.render([int(x) for x in a.ids.split(",") if x.strip()])
        return 0
    except KeyboardInterrupt:
        emit("error", message="Stopped.", fatal=True)
        return 130
    except Exception as e:  # every failure reaches the app as a readable message
        known = type(e).__name__ in ("MediaError", "GeminiError", "ValueError")
        emit("error", message=str(e) if known else f"Unexpected problem: {e}", fatal=True,
             detail=None if known else traceback.format_exc()[-2000:])
        return 1


if __name__ == "__main__":
    sys.exit(main())
