"""Shorts pipeline against a local fake Gemini: transcript -> suggest -> approve -> more -> render."""
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(__file__)
ENGINE = os.path.join(HERE, "..")
CALLS = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, headers=None):
        b = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        assert self.headers.get("x-goog-api-key") == "TESTKEY"
        self._json({"models": []})

    def do_DELETE(self):
        self._json({})

    def do_POST(self):
        assert self.headers.get("x-goog-api-key") == "TESTKEY"
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        host = f"http://{self.headers['Host']}"
        if self.path.startswith("/upload/v1beta/files"):
            return self._json({}, {"X-Goog-Upload-URL": host + "/session/1"})
        if self.path.startswith("/session/"):
            CALLS.append(("upload", len(body)))
            return self._json({"file": {"uri": host + "/files/a", "name": "files/a", "state": "ACTIVE"}})
        req = json.loads(body)
        parts = req["contents"][0]["parts"]
        if any("file_data" in p for p in parts):
            CALLS.append(("transcribe",))
            segs = [{"start": t, "end": t + 5.5, "text": f"এটা বাক্য {i}"} for i, t in enumerate(range(0, 200, 6))]
            out = {"segments": segs}
        else:
            prompt = parts[0]["text"]
            if "OK" in prompt:
                return self._json({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})
            CALLS.append(("shorts", prompt))
            if "none" in prompt.split("already-suggested ranges:")[1][:10]:
                out = {"shorts": [{"title": "Big idea", "hook": "এটা বাক্য 1", "start": 6, "end": 40, "category": "valuable", "score": 8, "why": "clear advice"},
                                  {"title": "Funny bit", "hook": "x", "start": 60, "end": 95, "category": "viral", "score": 9, "why": "punchline"},
                                  {"title": "Overlaps", "hook": "x", "start": 10, "end": 35, "category": "viral", "score": 5, "why": "dup"}]}
            else:
                out = {"shorts": [{"title": "Third", "hook": "x", "start": 120, "end": 150, "category": "viral", "score": 7, "why": "story"}]}
        self._json({"candidates": [{"content": {"parts": [{"text": json.dumps(out)}]}}]})


def cli(args, env):
    r = subprocess.run([sys.executable, "-m", "podcut_engine", *args], cwd=ENGINE, capture_output=True, text=True, env=env)
    ev = [json.loads(l) for l in r.stdout.splitlines() if l.startswith("{")]
    assert r.returncode == 0, (ev[-1] if ev else r.stderr)
    return ev


def test_shorts_flow(footage, tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = dict(os.environ, PODCUT_GEMINI_KEY="TESTKEY", PODCUT_GEMINI_BASE=f"http://127.0.0.1:{srv.server_port}")
    f = footage["files"]
    proj = {"id": "s1", "name": "Shorts Test", "people": [
        {"id": "host", "name": "Host", "mics": [{"path": f["host_mic"]}], "camera": [f["host_a"], f["host_b"]]},
        {"id": "guest1", "name": "Guest 1", "mics": [{"path": f["guest1_mic"]}], "camera": [f["guest1_cam"]]}],
        "angles": [{"id": "wide", "name": "Wide", "kind": "wide", "shows": ["host", "guest1"], "files": [f["wide"]]}],
        "cache_dir": str(tmp_path / "c"), "export_dir": str(tmp_path / "e")}
    pj = tmp_path / "p.json"
    pj.write_text(json.dumps(proj))
    cli(["analyze", str(pj)], env)
    cli(["build", str(pj)], env)
    cli(["gemini-test"], env)
    cli(["shorts-suggest", str(pj), "--type", "both", "--count", "3"], env)
    store = json.load(open(tmp_path / "c" / "shorts.json"))
    assert [it["title"] for it in store["items"]] == ["Big idea", "Funny bit"]  # overlapping one dropped
    tx = json.load(open(tmp_path / "c" / "transcript.json"))
    assert tx["segments"] and all(s.get("speaker") in ("Host", "Guest 1", None) for s in tx["segments"])
    assert os.path.exists(tmp_path / "e" / "Shorts Test.srt")
    cli(["shorts-status", str(pj), "--decisions", json.dumps({"1": "approved", "2": "rejected"})], env)
    cli(["shorts-suggest", str(pj), "--type", "viral", "--count", "2"], env)  # 'generate more' excludes earlier picks
    store = json.load(open(tmp_path / "c" / "shorts.json"))
    assert len(store["items"]) == 3 and store["items"][2]["title"] == "Third"
    assert sum(1 for c in CALLS if c[0] == "transcribe") == 1  # transcript reused, not re-sent
    ev = cli(["shorts-render", str(pj), "--ids", "1"], env)
    files = ev[-1]["files"]
    assert len(files) == 1 and os.path.exists(files[0])
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", files[0]],
                                      capture_output=True, text=True).stdout)
    v = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1080, 1920)
    dur = float(probe["format"]["duration"])
    it = store["items"][0]
    assert abs(dur - it["duration"]) < 0.5, (dur, it["duration"])
    assert os.path.exists(files[0][:-4] + ".srt") and os.path.exists(files[0][:-4] + ".xml")
    srv.shutdown()
