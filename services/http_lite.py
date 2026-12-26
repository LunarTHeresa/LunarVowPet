"""Zero-bloat stdlib HTTP helper for background update & weather checks without importing httpx."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class _SimpleHttpResponse:
    status_code: int
    text: str

    def json(self) -> Any:
        return json.loads(self.text)


def _send_urllib(
    method: str,
    url: str,
    headers: Dict[str, str],
    payload: Optional[Dict[str, Any]],
    timeout: float,
    bypass_proxy: bool,
) -> _SimpleHttpResponse:
    req_headers = dict(headers)
    data: Optional[bytes] = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
    opener = (
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if bypass_proxy
        else urllib.request.build_opener()
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            text = raw.decode("utf-8", errors="replace")
            return _SimpleHttpResponse(status_code=int(getattr(resp, "status", 200)), text=text)
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        return _SimpleHttpResponse(status_code=int(exc.code), text=err_text)


def _request_json(
    method: str,
    url: str,
    headers: Dict[str, str],
    payload: Optional[Dict[str, Any]],
    timeout: float,
) -> _SimpleHttpResponse:
    """Execute HTTP GET/POST via stdlib urllib using system proxy, falling back direct on proxy failure."""
    try:
        return _send_urllib(method, url, headers, payload, timeout, bypass_proxy=False)
    except (urllib.error.URLError, TimeoutError, OSError):
        return _send_urllib(method, url, headers, payload, timeout, bypass_proxy=True)
