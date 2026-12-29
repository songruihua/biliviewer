"""Notification dispatchers (DingTalk custom robot) for new Bilibili uploads."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import urllib.parse
from typing import Any

import requests


def format_duration_text(seconds: int) -> str:
    """Format duration in seconds into MM:SS or H:MM:SS."""
    sec = max(0, int(seconds or 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def sign_dingtalk_webhook(
    webhook: str,
    secret: str,
    timestamp_ms: int | None = None,
) -> str:
    """Append DingTalk HMAC-SHA256 timestamp and sign query params when secret is set."""
    clean_url = webhook.strip()
    clean_secret = secret.strip()
    if not clean_secret:
        return clean_url

    ts = str(timestamp_ms if timestamp_ms is not None else int(time.time() * 1000))
    string_to_sign = f"{ts}\n{clean_secret}"
    hmac_code = hmac.new(
        clean_secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
    sep = "&" if "?" in clean_url else "?"
    return f"{clean_url}{sep}timestamp={ts}&sign={sign}"


def build_dingtalk_messages(videos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build DingTalk markdown payloads showing channel name, video title, and watch URL."""
    if not videos:
        return []

    if len(videos) <= 3:
        payloads: list[dict[str, Any]] = []
        for v in videos:
            channel = str(v.get("channel_name") or f"UID {v.get('uid', '')}").strip()
            title = str(v.get("title") or v.get("bvid") or "").strip()
            bvid = str(v.get("bvid") or "").strip()
            url = f"https://www.bilibili.com/video/{urllib.parse.quote(bvid)}"
            dur = format_duration_text(int(v.get("duration") or 0))
            tname = str(v.get("tname") or "").strip()
            meta_parts = [f"时长 {dur}"]
            if tname:
                meta_parts.append(f"分区 {tname}")

            payloads.append(
                {
                    "msgtype": "markdown",
                    "markdown": {
                        "title": f"{channel}：{title}",
                        "text": (
                            f"### [B站更新] {channel}\n"
                            f"> **{title}**\n\n"
                            f"- {' · '.join(meta_parts)}\n"
                            f"- [点击观看视频]({url}) · BiliViewer"
                        ),
                    },
                }
            )
        return payloads

    first_channel = str(videos[0].get("channel_name") or "订阅频道").strip()
    lines = [f"### [B站更新] 共发现 {len(videos)} 个新视频（BiliViewer）\n"]
    max_items = 12
    for v in videos[:max_items]:
        channel = str(v.get("channel_name") or f"UID {v.get('uid', '')}").strip()
        title = str(v.get("title") or v.get("bvid") or "").strip()
        bvid = str(v.get("bvid") or "").strip()
        url = f"https://www.bilibili.com/video/{urllib.parse.quote(bvid)}"
        lines.append(f"- **{channel}**：[{title}]({url})")
    if len(videos) > max_items:
        lines.append(f"\n> 还有 {len(videos) - max_items} 个新视频，请在看板查看。")

    return [
        {
            "msgtype": "markdown",
            "markdown": {
                "title": f"B站更新：{len(videos)} 个新视频（{first_channel} 等）",
                "text": "\n".join(lines),
            },
        }
    ]


def send_dingtalk_payload(
    webhook: str,
    payload: dict[str, Any],
    *,
    secret: str = "",
    timeout: float = 10.0,
) -> tuple[bool, str]:
    """Post a single JSON payload to DingTalk and validate its response."""
    clean_webhook = webhook.strip()
    if not clean_webhook:
        return False, "请先填写钉钉机器人 Webhook 地址"

    target_url = sign_dingtalk_webhook(clean_webhook, secret)
    try:
        resp = requests.post(target_url, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as exc:
        return False, f"钉钉请求失败: {exc}"
    except ValueError as exc:
        return False, f"钉钉响应解析失败: {exc}"

    if int(data.get("errcode", -1)) != 0:
        return False, f"钉钉返回错误 ({data.get('errcode')}): {data.get('errmsg', '')}"
    return True, "ok"


def send_dingtalk_test(webhook: str, secret: str = "") -> tuple[bool, str]:
    """Send a test notification to verify DingTalk webhook and secret."""
    payload = {
        "msgtype": "markdown",
        "markdown": {
            "title": "BiliViewer 测试通知：推送通道正常",
            "text": (
                "### [B站更新] BiliViewer 测试通知\n"
                "> 钉钉机器人连接正常！后续发现新视频时将自动发送频道名与视频标题。\n\n"
                "- 示例格式：**木鱼水心**：视频标题"
            ),
        },
    }
    return send_dingtalk_payload(webhook, payload, secret=secret)


def notify_new_videos(settings: dict[str, str], videos: list[dict[str, Any]]) -> tuple[bool, str]:
    """Dispatch notifications for newly discovered videos according to saved settings."""
    if not videos:
        return True, ""
    if settings.get("dingtalk_enabled") != "1":
        return True, ""
    webhook = (settings.get("dingtalk_webhook") or "").strip()
    if not webhook:
        return False, "未配置钉钉 Webhook"
    secret = (settings.get("dingtalk_secret") or "").strip()

    messages = build_dingtalk_messages(videos)
    for idx, payload in enumerate(messages):
        ok, err = send_dingtalk_payload(webhook, payload, secret=secret)
        if not ok:
            return False, err
        if idx < len(messages) - 1:
            time.sleep(0.25)
    return True, "ok"
