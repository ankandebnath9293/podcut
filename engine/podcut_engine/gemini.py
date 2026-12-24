"""Minimal Gemini API client (Google AI Studio key). Standard library only.
The key is read from the environment by the caller and sent in a header, never in a URL or log."""
import http.client
import json
import os
import random
import time
import urllib.error
import urllib.request

API = os.environ.get("PODCUT_GEMINI_BASE", "https://generativelanguage.googleapis.com")
DEFAULT_MODEL = "gemini-3.8-flash"


class GeminiError(Exception):
    pass


class GeminiTruncated(GeminiError):
    """The answer hit the output limit; asking for a shorter piece works."""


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
        delay, busy = 5.0, 429
        for attempt in range(tries):
            req = urllib.request.Request(url, data=data, headers=h, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    payload = r.read()
                    return r.status, dict(r.headers), payload
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf-8", "replace")
                if e.code == 401 or (e.code in (400, 403) and "API key" in text):
                    raise GeminiError("Gemini rejected the API key. Check it in Settings.")
                if e.code == 403:
                    raise GeminiError(f"Gemini refused access: {_error_text(text)}")
                if e.code == 404 and "/models/" in url:
                    raise GeminiError(f"The Gemini model \"{self.model}\" isn't available to your key. In Settings, open "
                                      f"AI and set the model to {DEFAULT_MODEL}, or another current Flash model.")
                if e.code == 429 or e.code >= 500:
                    wait, busy = _retry_delay(text) or delay, e.code
                    self.emit("warning", code="gemini_wait",
                              message=f"Gemini free tier is busy or rate-limited. Retrying in {int(wait)} s.")
                    time.sleep(wait + random.random())
                    delay = min(delay * 2, 120)
                    continue
                raise GeminiError(f"Gemini error {e.code}: {_error_text(text)}")
            except (OSError, http.client.HTTPException) as e:  # offline, timeout, connection dropped mid-answer
                if attempt == tries - 1:
                    raise GeminiError(f"Can't reach Gemini (internet?): {e}")
                time.sleep(delay)
                delay = min(delay * 2, 120)
        raise GeminiError("Gemini's free limit is used up for now. Finished parts are saved, so try again later." if busy == 429
                          else f"Gemini is having problems right now (error {busy}). Try again in a few minutes.")

    def test(self):
        """One tiny real request, so a retired or blocked model shows up here and not in the middle of a job."""
        self._call("POST", f"{self.base}/v1beta/models/{self.model}:generateContent",
                   {"contents": [{"role": "user", "parts": [{"text": "Reply with OK."}]}]}, tries=2)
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

    def generate_json(self, parts, schema):
        body = {"contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseMimeType": "application/json", "responseSchema": schema}}
        _, _, payload = self._call("POST", f"{self.base}/v1beta/models/{self.model}:generateContent", body)
        resp = json.loads(payload)
        if any(c.get("finishReason") == "MAX_TOKENS" for c in resp.get("candidates", [])):
            raise GeminiTruncated("Gemini's answer was too long and got cut off. Try again.")
        try:
            text = "".join(p.get("text", "") for p in resp["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError):
            reason = (resp.get("promptFeedback") or {}).get("blockReason") or "empty answer"
            raise GeminiError(f"Gemini returned no result ({reason}).")
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            raise GeminiError("Gemini's answer wasn't valid JSON. Try again.")


def _error_text(text):
    try:
        return json.loads(text)["error"]["message"][:300]
    except (ValueError, KeyError, TypeError):
        return text[:300]


def _retry_delay(text):
    try:
        for d in json.loads(text).get("error", {}).get("details", []):
            if "retryDelay" in d:
                return float(str(d["retryDelay"]).rstrip("s"))
    except Exception:
        return None
    return None
