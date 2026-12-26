"""Built-in GitHub Releases version comparison and one-click update checker."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Tuple

from core.version import APP_VERSION, RELEASES_API_URL, RELEASES_PAGE_URL
from services.http_lite import _request_json


def parse_semver(tag: str) -> Tuple[int, int, int]:
    """Parse version tag like 'v1.0.2' or '1.2.3-rc1' into a 3-int comparable tuple."""
    clean = str(tag or "").strip()
    m = re.search(r"(\d+(?:\.\d+)*)", clean)
    if not m:
        return (0, 0, 0)
    parts = [int(p) for p in m.group(1).split(".")[:3]]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


def is_newer_version(latest: str, current: str) -> bool:
    """Return True strictly when latest release semver is higher than current."""
    return parse_semver(latest) > parse_semver(current)


@dataclass
class UpdateInfo:
    """Structured GitHub Releases check outcome."""

    ok: bool
    has_update: bool
    current_version: str
    latest_version: str
    release_name: str = ""
    release_notes: str = ""
    release_url: str = RELEASES_PAGE_URL
    download_url: str = RELEASES_PAGE_URL
    error: str = ""


def _trim_notes(body: str, limit: int = 180) -> str:
    lines = [ln.strip() for ln in (body or "").splitlines() if ln.strip()]
    joined = " · ".join(lines)
    if len(joined) > limit:
        return joined[: limit - 1] + "…"
    return joined


def check_github_update(current_version: str = APP_VERSION, timeout: float = 8.0) -> UpdateInfo:
    """Query GitHub Releases API for the newest version, with safe proxy fallback."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"LunarVowDesktopPet/{current_version}",
    }
    try:
        resp = _request_json("GET", RELEASES_API_URL, headers, None, timeout)
    except Exception as exc:
        return UpdateInfo(
            ok=False,
            has_update=False,
            current_version=current_version,
            latest_version=current_version,
            error=f"检查更新失败：网络连接异常 ({type(exc).__name__})",
        )

    if resp.status_code in (403, 429):
        return UpdateInfo(
            ok=False,
            has_update=False,
            current_version=current_version,
            latest_version=current_version,
            error="GitHub 请求受限 (403/429)，可稍后重试或点击网页查看。",
        )
    if resp.status_code == 404:
        return UpdateInfo(
            ok=False,
            has_update=False,
            current_version=current_version,
            latest_version=current_version,
            error="暂未检测到公开的 Release 版本 (404)。",
        )
    if resp.status_code != 200:
        return UpdateInfo(
            ok=False,
            has_update=False,
            current_version=current_version,
            latest_version=current_version,
            error=f"检查更新失败：GitHub 返回状态码 {resp.status_code}",
        )

    try:
        data = resp.json()
    except Exception:
        return UpdateInfo(
            ok=False,
            has_update=False,
            current_version=current_version,
            latest_version=current_version,
            error="检查更新失败：返回数据格式异常。",
        )

    latest_tag = str(data.get("tag_name") or "").strip() or current_version
    release_name = str(data.get("name") or latest_tag).strip()
    release_url = str(data.get("html_url") or RELEASES_PAGE_URL).strip() or RELEASES_PAGE_URL
    notes = _trim_notes(str(data.get("body") or ""))

    download_url = release_url
    assets = data.get("assets") or []
    if isinstance(assets, list):
        exe_urls = [
            str(a.get("browser_download_url") or "")
            for a in assets
            if isinstance(a, dict) and str(a.get("name") or "").lower().endswith(".exe")
        ]
        zip_urls = [
            str(a.get("browser_download_url") or "")
            for a in assets
            if isinstance(a, dict) and str(a.get("name") or "").lower().endswith(".zip")
        ]
        if exe_urls and exe_urls[0]:
            download_url = exe_urls[0]
        elif zip_urls and zip_urls[0]:
            download_url = zip_urls[0]

    has_update = is_newer_version(latest_tag, current_version)
    return UpdateInfo(
        ok=True,
        has_update=has_update,
        current_version=current_version,
        latest_version=latest_tag,
        release_name=release_name,
        release_notes=notes,
        release_url=release_url,
        download_url=download_url,
    )
