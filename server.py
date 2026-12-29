"""HTTP server and REST API for the BiliViewer dashboard."""

from __future__ import annotations

import json
import mimetypes
import os
import urllib.parse
import xml.sax.saxutils as xml_utils
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from auth import AuthManager
from bili_client import extract_uids_from_text
from notifier import send_dingtalk_test
from refresher import HHMM_PATTERN, RefreshManager, compute_next_auto_refresh_at
from storage import Storage
from version import VERSION


def build_opml(channels: list[dict[str, Any]]) -> str:
    """Build a basic OPML outline listing all channels."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<opml version="2.0">',
        "  <head><title>BiliViewer Channels</title></head>",
        "  <body>",
    ]
    for ch in channels:
        uid = xml_utils.escape(str(ch["uid"]))
        name = xml_utils.escape(str(ch["name"] or f"UID {uid}"))
        url = xml_utils.escape(f"https://space.bilibili.com/{uid}")
        lines.append(f'    <outline text="{name}" title="{name}" htmlUrl="{url}" />')
    lines.extend(["  </body>", "</opml>"])
    return "\n".join(lines) + "\n"


def create_handler(
    storage: Storage,
    refresher: RefreshManager,
    auth: AuthManager,
    static_dir: Path,
) -> type[BaseHTTPRequestHandler]:
    """Create a request handler class bound to application dependencies."""

    class DashboardHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep console output focused on startup/errors rather than polling noise.
            return

        def _client_ip(self) -> str:
            real_ip = (self.headers.get("X-Real-IP") or "").strip()
            if real_ip:
                return real_ip
            xff = (self.headers.get("X-Forwarded-For") or "").strip()
            if xff:
                return xff.split(",")[0].strip()
            return str(self.client_address[0])

        def _is_https(self) -> bool:
            return (self.headers.get("X-Forwarded-Proto") or "").strip().lower() == "https"

        def _is_authenticated(self) -> bool:
            return auth.is_request_authenticated(self.headers.get("Cookie") or "")

        def _send_json(
            self,
            payload: Any,
            status: int = HTTPStatus.OK,
            *,
            extra_headers: dict[str, str] | None = None,
        ) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_text(
            self,
            text: str,
            *,
            content_type: str = "text/plain; charset=utf-8",
            filename: str = "",
        ) -> None:
            body = text.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > 5 * 1024 * 1024:
                raise ValueError("请求体过大")
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("请求体必须是 JSON 对象")
            return data

        def _serve_static(self, rel_path: str) -> None:
            clean = rel_path.lstrip("/") or "index.html"
            target = (static_dir / clean).resolve()
            root = static_dir.resolve()
            if root not in target.parents and target != root:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            if not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            content_type, _ = mimetypes.guess_type(str(target))
            if not content_type:
                content_type = "application/octet-stream"
            if content_type.startswith("text/") or content_type in (
                "application/javascript",
                "application/json",
            ):
                content_type += "; charset=utf-8"
            data = target.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                self._serve_static("index.html")
                return
            if path.startswith("/static/"):
                self._serve_static(path[len("/static/") :])
                return

            if path == "/api/auth/status":
                self._send_json(
                    {
                        "auth_enabled": auth.enabled,
                        "authenticated": self._is_authenticated(),
                    }
                )
                return

            if path.startswith("/api/") and not self._is_authenticated():
                self._send_json(
                    {"ok": False, "auth_required": True, "error": "请先登录"},
                    status=HTTPStatus.UNAUTHORIZED,
                )
                return

            if path == "/api/state":
                summary = storage.get_summary()
                summary["version"] = VERSION
                summary["refresh"] = refresher.get_status()
                next_at, sleeping = compute_next_auto_refresh_at(summary["settings"])
                summary["next_auto_refresh_at"] = next_at
                summary["auto_refresh_sleeping"] = sleeping
                self._send_json(summary)
                return

            if path == "/api/refresh/status":
                self._send_json(refresher.get_status())
                return

            if path == "/api/channels":
                channels = storage.list_channels(enabled_only=False)
                self._send_json({"items": channels})
                return

            if path == "/api/videos":
                tab = (qs.get("tab") or ["unread"])[0]
                uid = (qs.get("uid") or [""])[0]
                category = (qs.get("category") or [""])[0]
                query = (qs.get("q") or [""])[0]
                hours = int((qs.get("hours") or ["0"])[0] or 0)
                limit = min(int((qs.get("limit") or ["120"])[0] or 120), 500)
                offset = max(int((qs.get("offset") or ["0"])[0] or 0), 0)
                result = storage.query_videos(
                    tab=tab,
                    uid=uid,
                    category=category,
                    query=query,
                    hours=hours,
                    limit=limit,
                    offset=offset,
                )
                self._send_json(result)
                return

            if path == "/api/channels/export":
                fmt = (qs.get("format") or ["txt"])[0]
                channels = storage.list_channels(enabled_only=False)
                if fmt == "opml":
                    self._send_text(
                        build_opml(channels),
                        content_type="application/xml; charset=utf-8",
                        filename="biliviewer.opml",
                    )
                else:
                    lines = "".join(f"https://space.bilibili.com/{c['uid']}\n" for c in channels)
                    self._send_text(lines, filename="list.txt")
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
            except ValueError as exc:
                self._send_json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/auth/login":
                candidate = str(body.get("password") or "")
                ok, err_msg, retry_after = auth.attempt_login(candidate, self._client_ip())
                if not ok:
                    status = (
                        HTTPStatus.TOO_MANY_REQUESTS if retry_after > 0 else HTTPStatus.UNAUTHORIZED
                    )
                    self._send_json({"ok": False, "error": err_msg}, status=status)
                    return
                token = auth.create_session_token()
                cookie_header = auth.build_set_cookie_header(token, secure=self._is_https())
                self._send_json(
                    {"ok": True, "authenticated": True},
                    extra_headers={"Set-Cookie": cookie_header},
                )
                return

            if path == "/api/auth/logout":
                clear_cookie = auth.build_clear_cookie_header(secure=self._is_https())
                self._send_json(
                    {"ok": True, "authenticated": False},
                    extra_headers={"Set-Cookie": clear_cookie},
                )
                return

            if path.startswith("/api/") and not self._is_authenticated():
                self._send_json(
                    {"ok": False, "auth_required": True, "error": "请先登录"},
                    status=HTTPStatus.UNAUTHORIZED,
                )
                return

            if path == "/api/refresh":
                uids = body.get("uids")
                uid = str(body.get("uid") or "").strip()
                if uid and not uids:
                    uids = [uid]
                stale_minutes = int(body.get("stale_minutes") or 0)
                mode = str(body.get("mode") or "all")
                res = refresher.start_refresh(
                    uids=uids,
                    mode=mode,
                    stale_minutes=stale_minutes,
                )
                self._send_json(res)
                return

            if path == "/api/refresh/stop":
                stopped = refresher.stop_refresh()
                self._send_json({"ok": stopped, "status": refresher.get_status()})
                return

            if path == "/api/videos/read":
                bvids = body.get("bvids")
                bvid = str(body.get("bvid") or "").strip()
                if bvid and not bvids:
                    bvids = [bvid]
                uid = str(body.get("uid") or "").strip()
                category = str(body.get("category") or "").strip()
                mark_all = bool(body.get("all"))
                is_read = 1 if body.get("is_read", True) else 0
                updated = storage.mark_videos_read(
                    bvids=bvids,
                    uid=uid,
                    category=category,
                    mark_all=mark_all,
                    is_read=is_read,
                )
                self._send_json({"ok": True, "updated": updated})
                return

            if path == "/api/videos/star":
                bvid = str(body.get("bvid") or "").strip()
                starred = body.get("starred")
                new_state = storage.toggle_star(bvid, starred=starred)
                if new_state is None:
                    self._send_json({"ok": False, "error": "视频不存在"}, status=HTTPStatus.NOT_FOUND)
                else:
                    self._send_json({"ok": True, "is_starred": new_state})
                return

            if path == "/api/channels/import":
                source = str(body.get("source") or "text")
                category = str(body.get("category") or "默认").strip() or "默认"
                if source == "list_file":
                    res = storage.sync_from_list_file()
                    self._send_json({"ok": True, **res})
                    return
                raw_text = str(body.get("text") or "")
                uids = extract_uids_from_text(raw_text)
                if not uids:
                    self._send_json(
                        {"ok": False, "error": "未识别到 B 站频道链接或 UID"},
                        status=HTTPStatus.BAD_REQUEST,
                    )
                    return
                added = storage.add_channels(uids, category=category)
                storage.export_to_list_file()
                if body.get("refresh_new", True) and added > 0:
                    refresher.start_refresh(uids=uids)
                self._send_json({"ok": True, "found": len(uids), "imported": added})
                return

            if path == "/api/channels/update":
                uid = str(body.get("uid") or "").strip()
                if not uid:
                    self._send_json({"ok": False, "error": "缺少 uid"}, status=HTTPStatus.BAD_REQUEST)
                    return
                if body.get("delete"):
                    deleted = storage.delete_channel(uid)
                    self._send_json({"ok": deleted})
                    return
                ok = storage.update_channel(
                    uid,
                    category=body.get("category"),
                    pinned=body.get("pinned"),
                    enabled=body.get("enabled"),
                )
                self._send_json({"ok": ok})
                return

            if path == "/api/settings":
                allowed = {
                    "auto_refresh_minutes",
                    "auto_mark_read_on_open",
                    "initial_unread_hours",
                    "auto_refresh_window_enabled",
                    "auto_refresh_start",
                    "auto_refresh_end",
                    "dingtalk_enabled",
                    "dingtalk_webhook",
                    "dingtalk_secret",
                    "browser_notify_enabled",
                }
                for key, val in body.items():
                    if key not in allowed:
                        continue
                    str_val = str(val).strip()
                    if key in ("auto_refresh_start", "auto_refresh_end") and not HHMM_PATTERN.match(str_val):
                        self._send_json(
                            {"ok": False, "error": "时间格式无效，请使用 HH:MM"},
                            status=HTTPStatus.BAD_REQUEST,
                        )
                        return
                    if key in ("auto_refresh_window_enabled", "dingtalk_enabled", "browser_notify_enabled"):
                        str_val = "1" if str_val in ("1", "true", "True") else "0"
                    storage.set_setting(key, str_val)
                self._send_json({"ok": True, "settings": storage.get_settings()})
                return

            if path == "/api/notify/test":
                saved = storage.get_settings()
                webhook = str(
                    body.get("webhook") if "webhook" in body else saved.get("dingtalk_webhook", "")
                ).strip()
                secret = str(
                    body.get("secret") if "secret" in body else saved.get("dingtalk_secret", "")
                ).strip()
                ok, msg = send_dingtalk_test(webhook, secret=secret)
                status = HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST
                self._send_json({"ok": ok, "error": "" if ok else msg}, status=status)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return DashboardHandler


def start_server(
    base_dir: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    password: str | None = None,
) -> tuple[ThreadingHTTPServer, Storage, RefreshManager, AuthManager]:
    """Initialize storage, auth, scheduler, and bind HTTP server."""
    db_path = base_dir / "data" / "biliviewer.db"
    list_path = base_dir / "list.txt"
    static_dir = base_dir / "static"

    storage = Storage(db_path=db_path, list_path=list_path)
    storage.sync_from_list_file()
    effective_password = (
        os.environ.get("BILIVIEWER_PASSWORD", "") if password is None else password
    )
    auth = AuthManager(storage=storage, password=effective_password)
    refresher = RefreshManager(storage=storage)
    refresher.start_auto_scheduler()

    handler_cls = create_handler(storage, refresher, auth, static_dir)
    server = ThreadingHTTPServer((host, port), handler_cls)
    return server, storage, refresher, auth
