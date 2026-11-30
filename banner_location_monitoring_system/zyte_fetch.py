"""
zyte_fetch.py - Zyte API fallback for sites that block GitHub's servers.

Some store locators answer a normal PC but refuse GitHub Actions' data-centre
IPs (403, or a Cloudflare check that never clears). Scrapers try the site
directly first and switch to Zyte only when blocked, so Zyte is paid for only
when it is actually needed.

    from zyte_fetch import ZyteSession, zyte_available
    session = ZyteSession()                 # drop-in for requests.Session().get
    r = session.get(url); r.raise_for_status(); r.text

Key: ZYTE_API_KEY env var (GitHub secret) or the repo-root .env file.

Using it from a scraper in <analyst>_banner/:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from zyte_fetch import ZyteSession, zyte_available
"""
from __future__ import annotations

import base64
import os
import time
from pathlib import Path

import requests

API_URL = "https://api.zyte.com/v1/extract"
RETRY_STATUS = {429, 500, 503, 520, 521}  # Zyte API: rate limit / temporary ban - try again


def zyte_key() -> str:
    key = os.environ.get("ZYTE_API_KEY", "").strip()
    if key:
        return key
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith("ZYTE_API_KEY="):
                return line.split("=", 1)[1].strip().strip("\"'")
    return ""


def zyte_available() -> bool:
    return bool(zyte_key())


class ZyteResponse:
    """The parts of requests.Response the scrapers use."""

    def __init__(self, url: str, status_code: int, text: str):
        self.url, self.status_code, self.text = url, status_code, text

    @property
    def ok(self) -> bool:
        return self.status_code < 400

    def raise_for_status(self) -> None:
        if not self.ok:
            raise requests.HTTPError(f"{self.status_code} (via Zyte) for url: {self.url}", response=self)


class ZyteSession:
    """requests.Session-like: .get(url) fetches the page through the Zyte API."""

    def __init__(self, retries: int = 4):
        self.key = zyte_key()
        if not self.key:
            raise RuntimeError("ZYTE_API_KEY is not set - cannot use the Zyte fallback")
        self.retries = retries
        self.http = requests.Session()

    def get(self, url: str, headers=None, timeout: int = 180, **_) -> ZyteResponse:  # noqa: ARG002
        return self._fetch(url, {}, timeout)

    def post(self, url: str, json_body=None, headers: dict | None = None, timeout: int = 180) -> ZyteResponse:
        """POST (e.g. a JSON / GraphQL API) through Zyte."""
        import json as _json
        req = {"httpRequestMethod": "POST", "httpRequestText": _json.dumps(json_body)}
        hdrs = {"content-type": "application/json", **(headers or {})}
        req["customHttpRequestHeaders"] = [{"name": k, "value": v} for k, v in hdrs.items()]
        return self._fetch(url, req, timeout)

    def _fetch(self, url: str, extra: dict, timeout: int) -> ZyteResponse:
        last = ""
        for attempt in range(self.retries):
            try:
                r = self.http.post(API_URL, auth=(self.key, ""), timeout=timeout,
                                   json={"url": url, "httpResponseBody": True, **extra})
            except requests.RequestException as exc:
                last = str(exc)
            else:
                if r.ok:
                    j = r.json()
                    body = base64.b64decode(j.get("httpResponseBody", "")).decode("utf-8", "replace")
                    return ZyteResponse(url, int(j.get("statusCode") or 200), body)
                last = f"Zyte API {r.status_code}: {r.text[:200]}"
                if r.status_code not in RETRY_STATUS:
                    break
            time.sleep(3 * (attempt + 1))
        raise requests.ConnectionError(f"Zyte fetch failed for {url}: {last}")
