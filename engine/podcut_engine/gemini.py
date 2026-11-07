"""Minimal Gemini API client (Google AI Studio key). Standard library only.
The key is read from the environment by the caller and sent in a header, never in a URL or log."""
import json
import os
import random
import time
import urllib.error
import urllib.request

API = os.environ.get("PODCUT_GEMINI_BASE", "https://generativelanguage.googleapis.com")
DEFAULT_MODEL = "gemini-2.5-flash"


class GeminiError(Exception):
    pass


class Gemini:
    def __init__(self, key, model=None, base=API, timeout=900, emit=None):
        if not key:
            raise GeminiError("No Gemini API key. Add one in PodCut Settings (free from Google AI Studio).")
        self.key = key
        self.model = model or DEFAULT_MODEL
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.emit = emit or (lambda *a, **k: None)

    def _call(self, method, url, body=None, headers=None, raw=False, tries=6):
        h = {"x-goog-api-key": self.key}
        h.update(headers or {})
        data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
        if data is not None and "Content-Type" not in h and not raw:
            h["Content-Type"] = "application/json"
        delay = 5.0
        for attempt in range(tries):
            req = urllib.request.Request(url, data=data, headers=h, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    payload = r.read()
                    return r.status, dict(r.headers), payload
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf-8", "replace")
                if e.code in (400, 401, 403) and ("API key" in text or "PERMISSION_DENIED" in text or e.code != 400):
                    raise GeminiError("Gemini rejected the API key. Check it in Settings.")
                if e.code == 429 or e.code >= 500:
                    wait = _retry_delay(text) or delay
                    self.emit("warning", code="gemini_wait",
                              message=f"Gemini free tier is busy or rate-limited. Retrying in {int(wait)} s.")
                    time.sleep(wait + random.random())
                    delay = min(delay * 2, 120)
                    continue
                raise GeminiError(f"Gemini error {e.code}: {text[:300]}")
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt == tries - 1:
                    raise GeminiError(f"Can't reach Gemini (internet?): {e}")
                time.sleep(delay)
                delay = min(delay * 2, 120)
        raise GeminiError("Gemini kept refusing (free-tier daily limit reached?). Try again later.")

    def test(self):
        self._call("GET", f"{self.base}/v1beta/models?pageSize=1")
        return True

    def upload(self, path, mime):
        size = os.path.getsize(path)
        _, hdrs, _ = self._call("POST", f"{self.base}/upload/v1beta/files",
                                {"file": {"display_name": os.path.basename(path)}},
                                {"X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                                 "X-Goog-Upload-Header-Content-Length": str(size),
                                 "X-Goog-Upload-Header-Content-Type": mime})
        url = next((v for k, v in hdrs.items() if k.lower() == "x-goog-upload-url"), None)
        if not url:
            raise GeminiError("Gemini upload didn't start.")
        with open(path, "rb") as f:
            blob = f.read()
        _, _, payload = self._call("POST", url, blob, {"Content-Length": str(size), "X-Goog-Upload-Offset": "0",
                                                       "X-Goog-Upload-Command": "upload, finalize"}, raw=True)
        info = json.loads(payload)["file"]
        t0 = time.time()
        while info.get("state") == "PROCESSING" and time.time() - t0 < 600:
            time.sleep(3)
            _, _, p = self._call("GET", f"{self.base}/v1beta/{info['name']}")
            info = json.loads(p)
        if info.get("state") not in (None, "ACTIVE"):
            raise GeminiError(f"Gemini couldn't process the audio ({info.get('state')}).")
        return info["uri"], info["name"]

    def delete(self, name):
        try:
            self._call("DELETE", f"{self.base}/v1beta/{name}", tries=1)
        except GeminiError:
            pass

    def generate_json(self, parts, schema, temperature=0.4):
        body = {"contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema,
                                     "temperature": temperature}}
        _, _, payload = self._call("POST", f"{self.base}/v1beta/models/{self.model}:generateContent", body)
        resp = json.loads(payload)
        try:
            text = "".join(p.get("text", "") for p in resp["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError):
            reason = (resp.get("promptFeedback") or {}).get("blockReason") or "empty answer"
            raise GeminiError(f"Gemini returned no result ({reason}).")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            raise GeminiError("Gemini's answer wasn't valid JSON. Try again.")


def _retry_delay(text):
    try:
        for d in json.loads(text).get("error", {}).get("details", []):
            if "retryDelay" in d:
                return float(str(d["retryDelay"]).rstrip("s"))
    except Exception:
        return None
    return None
