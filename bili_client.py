"""Bilibili API client for fetching channel profiles and recent video uploads."""

from __future__ import annotations

import hashlib
import re
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any

import requests

APP_KEY = "1d8b6e7d45233436"
APP_SEC = "560c52ccd288fed045859ed18bffd973"
APP_USER_AGENT = (
    "Mozilla/5.0 BiliDroid/7.80.0 (bbcallen@gmail.com) "
    "os/android model/Pixel 7 mobi_app/android build/7800300 "
    "channel/bili innerVer/7800300 osVer/14 network/2"
)

UID_PATTERN = re.compile(r"space\.bilibili\.com/(\d+)")


@dataclass
class ChannelFetchResult:
    """Result of fetching a single Bilibili channel and its latest videos."""

    uid: str
    ok: bool
    channel: dict[str, Any] | None = None
    videos: list[dict[str, Any]] | None = None
    error: str = ""
    rate_limited: bool = False


def extract_uids_from_text(text: str) -> list[str]:
    """Extract unique Bilibili space UIDs from URLs, HTML bookmarks, or bare IDs."""
    seen: set[str] = set()
    uids: list[str] = []

    def add_uid(uid: str) -> None:
        if uid and uid.isdigit() and uid not in seen:
            seen.add(uid)
            uids.append(uid)

    for match in UID_PATTERN.finditer(text):
        add_uid(match.group(1))

    # Also support bare numeric UIDs placed on individual lines.
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.isdigit():
            add_uid(stripped)

    return uids


def normalize_https(url: str) -> str:
    """Normalize Bilibili image URLs from http:// to https://."""
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://"):
        return "https://" + url[len("http://") :]
    return url


def parse_duration_seconds(raw_duration: Any, raw_length: Any = "") -> int:
    """Convert numeric duration or MM:SS length string into integer seconds."""
    if isinstance(raw_duration, (int, float)) and raw_duration >= 0:
        return int(raw_duration)
    if isinstance(raw_length, str) and ":" in raw_length:
        parts = raw_length.strip().split(":")
        try:
            total = 0
            for part in parts:
                total = total * 60 + int(part)
            return total
        except ValueError:
            return 0
    return 0


def sign_app_params(params: dict[str, Any]) -> dict[str, Any]:
    """Sign request parameters for Bilibili's Android app API."""
    signed = {k: str(v) for k, v in params.items()}
    query = urllib.parse.urlencode(sorted(signed.items()))
    signed["sign"] = hashlib.md5((query + APP_SEC).encode("utf-8")).hexdigest()
    return signed


def _parse_video_item(item: dict[str, Any], uid: str, fallback_author: str) -> dict[str, Any] | None:
    """Normalize a single archive item from Bilibili API."""
    bvid = str(item.get("bvid") or "").strip()
    aid = str(item.get("param") or item.get("aid") or "").strip()
    if not bvid:
        return None
    ctime = int(item.get("ctime") or item.get("pubdate") or 0)
    return {
        "bvid": bvid,
        "uid": uid,
        "aid": aid,
        "title": str(item.get("title") or "").strip() or bvid,
        "cover": normalize_https(str(item.get("cover") or item.get("pic") or "")),
        "duration": parse_duration_seconds(item.get("duration"), item.get("length")),
        "play": int(item.get("play") or 0),
        "danmaku": int(item.get("danmaku") or 0),
        "ctime": ctime,
        "tname": str(item.get("tname") or ""),
        "author": str(item.get("author") or fallback_author or ""),
        "is_cooperation": 1 if item.get("is_cooperation") else 0,
        "is_ugcpay": 1 if (item.get("is_ugcpay") or item.get("ugc_pay")) else 0,
    }


class BiliClient:
    """Lightweight HTTP client for querying Bilibili channel profiles and uploads."""

    def __init__(self, timeout: float = 12.0, cookie: str = "") -> None:
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": APP_USER_AGENT})
        if cookie.strip():
            self.session.headers["Cookie"] = cookie.strip()

    def _app_get(self, path: str, extra_params: dict[str, Any]) -> dict[str, Any]:
        params = sign_app_params(
            {
                "appkey": APP_KEY,
                "build": "7800300",
                "mobi_app": "android",
                "platform": "android",
                "ts": str(int(time.time())),
                **extra_params,
            }
        )
        resp = self.session.get(
            f"https://app.bilibili.com{path}",
            params=params,
            timeout=self.timeout,
        )
        if resp.status_code in (412, 429):
            raise RateLimitError(f"HTTP {resp.status_code}")
        resp.raise_for_status()
        return resp.json()

    def fetch_channel(self, uid: str) -> ChannelFetchResult:
        """Fetch profile metadata and up to 20 latest videos for one UID."""
        try:
            payload = self._app_get("/x/v2/space", {"vmid": uid})
        except RateLimitError as exc:
            return ChannelFetchResult(uid=uid, ok=False, error=str(exc), rate_limited=True)
        except requests.RequestException as exc:
            return ChannelFetchResult(uid=uid, ok=False, error=f"网络错误: {exc}")
        except ValueError as exc:
            return ChannelFetchResult(uid=uid, ok=False, error=f"响应解析失败: {exc}")

        code = payload.get("code")
        if code in (-799, -509, -412):
            return ChannelFetchResult(
                uid=uid,
                ok=False,
                error=payload.get("message") or f"触发限流 ({code})",
                rate_limited=True,
            )
        if code != 0:
            return ChannelFetchResult(
                uid=uid,
                ok=False,
                error=payload.get("message") or f"接口错误 ({code})",
            )

        data = payload.get("data") or {}
        card = data.get("card") or {}
        name = str(card.get("name") or "").strip()
        if not name:
            return ChannelFetchResult(uid=uid, ok=False, error="未获取到 UP 主信息")

        channel = {
            "uid": uid,
            "name": name,
            "face": normalize_https(str(card.get("face") or "")),
            "fans": int(card.get("fans") or 0),
            "sign": str(card.get("sign") or "").strip(),
        }

        archive = data.get("archive") or {}
        raw_items = archive.get("item") or []

        # Fallback to archive cursor if space omits items while reporting videos exist.
        if not raw_items and int(archive.get("count") or 0) > 0:
            try:
                cursor_payload = self._app_get(
                    "/x/v2/space/archive/cursor",
                    {"vmid": uid, "ps": "20"},
                )
                if cursor_payload.get("code") == 0:
                    raw_items = (cursor_payload.get("data") or {}).get("item") or []
            except (RateLimitError, requests.RequestException, ValueError):
                pass

        videos: list[dict[str, Any]] = []
        for item in raw_items:
            parsed = _parse_video_item(item, uid=uid, fallback_author=name)
            if parsed:
                videos.append(parsed)

        return ChannelFetchResult(uid=uid, ok=True, channel=channel, videos=videos)


class RateLimitError(Exception):
    """Raised when Bilibili returns HTTP 412/429 or anti-bot rate limit codes."""
