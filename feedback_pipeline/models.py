"""Free-tier Gemini REST adapter. No SDK, paid fallback or local model download."""

import json
import math
import os
import re
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .themes import EXTRACTION_SCHEMA, SYSTEM_PROMPT


class ModelError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward a credential to an unexpected host.


class GeminiExtractor:
    name = "gemini"
    model = "gemini-3.1-flash-lite"

    def __init__(self, *, api_key=None, allow_remote=False, max_requests=20,
                 min_interval=12.0, timeout=45.0, retries=2, opener=None, sleep=time.sleep,
                 clock=time.monotonic, progress=None):
        if not allow_remote:
            raise ModelError("Gemini sends redacted comments to Google. Use --allow-remote-comments to opt in; review free-tier data terms first.")
        self.api_key = api_key or os.environ.get("GEMINI_API_KEY", "")
        if not self.api_key.strip():
            raise ModelError("Set GEMINI_API_KEY in your environment or .env using a Google AI Studio free-tier project. Never put the key in a data file.")
        if max_requests < 1 or retries < 0 or not math.isfinite(min_interval) or not 0 <= min_interval <= 60:
            raise ValueError("Invalid API request policy: positive request cap, nonnegative retries and interval in [0, 60] required")
        if not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("API timeout must be in (0, 60] seconds")
        self.max_requests = max_requests
        self.min_interval = min_interval
        self.timeout = timeout
        self.retries = retries
        self.opener = opener or build_opener(NoRedirect())
        self.sleep = sleep
        self.clock = clock
        self.progress = progress or (lambda text: None)
        self.calls = 0
        self.last_call = None

    def extract(self, segments):
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": json.dumps({"comments": segments}, ensure_ascii=False)}]}],
            "generationConfig": {
                "temperature": 0, "maxOutputTokens": 4096,
                "responseMimeType": "application/json", "responseSchema": EXTRACTION_SCHEMA,
            },
        }
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        for attempt in range(self.retries + 1):
            if self.calls >= self.max_requests:
                raise ModelError("API request cap reached. Completed extractions are cached; rerun to resume or explicitly increase --max-api-requests.")
            if self.last_call is not None:
                self.sleep(max(0, self.min_interval - (self.clock() - self.last_call)))
            self.last_call = self.clock()
            self.calls += 1
            self.progress(f"Gemini request {self.calls}/{self.max_requests}: {len(segments)} comment segment(s)")
            request = Request(endpoint, data=json.dumps(payload).encode(), method="POST",
                              headers={"Content-Type": "application/json", "x-goog-api-key": self.api_key})
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    raw = response.read(2_000_001)
                    if len(raw) > 2_000_000:
                        raise ModelError("Model response exceeded the safety size limit")
                    document = json.loads(raw)
                candidates = document.get("candidates", [])
                if not candidates or candidates[0].get("finishReason") != "STOP":
                    raise ModelError("Gemini returned blocked, missing or truncated output. No incomplete summary was written; inspect comment lengths/content and retry.")
                text = "".join(p.get("text", "") for p in candidates[0].get("content", {}).get("parts", [])
                               if not p.get("thought", False))
                return json.loads(text)
            except HTTPError as exc:
                # Do not echo provider bodies, request headers, comments or API keys.
                if exc.code not in {429, 500, 502, 503, 504}:
                    advice = {400: "Check the API key, project availability and supported model.",
                              401: "Check GEMINI_API_KEY.", 403: "Check key permissions, region and project eligibility.",
                              404: "The configured model may no longer be available; check Google's model documentation."}
                    raise ModelError(f"Gemini HTTP {exc.code}. {advice.get(exc.code, 'Request failed.')} No paid fallback was used.") from None
                if attempt == self.retries:
                    raise ModelError(f"Gemini HTTP {exc.code}: free quota exhausted or service unavailable. Retry later with the same cache; no paid fallback was used.") from None
                retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
                delay = min(30, float(retry_after)) if re.fullmatch(r"\d+(?:\.\d+)?", retry_after) else min(30, 2 ** (attempt + 1))
                self.sleep(delay)
            except (URLError, TimeoutError, socket.timeout):
                if attempt == self.retries:
                    raise ModelError("Gemini connection failed or timed out. Check internet access; completed extractions remain cached.") from None
                self.sleep(min(30, 2 ** (attempt + 1)))
            except (json.JSONDecodeError, UnicodeDecodeError, AttributeError, TypeError, KeyError):
                raise ModelError("Gemini returned malformed JSON or an unexpected response structure; no incomplete summary was written.") from None
        raise ModelError("Gemini extraction failed")


def load_env(path):
    """Read only the supported key; never execute shell syntax or overwrite the environment."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.removeprefix("export ").partition("=")
        if sep and key.strip() == "GEMINI_API_KEY":
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            os.environ.setdefault("GEMINI_API_KEY", value)
