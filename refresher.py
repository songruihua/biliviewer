"""Background refresh coordinator with gentle rate limiting and progress tracking."""

from __future__ import annotations

import random
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any

from bili_client import BiliClient
from notifier import notify_new_videos
from storage import Storage

HHMM_PATTERN = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm_minutes(value: str, fallback_minutes: int) -> int:
    """Parse an HH:MM string into minutes since midnight."""
    match = HHMM_PATTERN.match((value or "").strip())
    if not match:
        return fallback_minutes
    return int(match.group(1)) * 60 + int(match.group(2))


def is_within_schedule_window(now_dt: datetime, start_str: str, end_str: str) -> bool:
    """Return True if now_dt falls inside the [start, end) daily active window."""
    start = parse_hhmm_minutes(start_str, 7 * 60)
    end = parse_hhmm_minutes(end_str, 23 * 60)
    if start == end:
        return True
    cur = now_dt.hour * 60 + now_dt.minute
    if start < end:
        return start <= cur < end
    # Wrap-around window crossing midnight (e.g., 08:00 to 01:00).
    return cur >= start or cur < end


def compute_next_auto_refresh_at(
    settings: dict[str, str],
    now_ts: int | None = None,
) -> tuple[int, bool]:
    """Compute (next_run_timestamp, is_currently_sleeping_for_window)."""
    interval_min = int(settings.get("auto_refresh_minutes") or 0)
    if interval_min <= 0:
        return 0, False

    now = int(now_ts if now_ts is not None else time.time())
    last_full = int(settings.get("last_full_refresh_at") or 0)
    candidate = max(now, last_full + interval_min * 60) if last_full > 0 else now

    if settings.get("auto_refresh_window_enabled") != "1":
        return candidate, False

    start_str = settings.get("auto_refresh_start") or "07:00"
    end_str = settings.get("auto_refresh_end") or "23:00"
    now_dt = datetime.fromtimestamp(now)
    in_window_now = is_within_schedule_window(now_dt, start_str, end_str)

    candidate_dt = datetime.fromtimestamp(candidate)
    if is_within_schedule_window(candidate_dt, start_str, end_str):
        return candidate, not in_window_now

    start_min = parse_hhmm_minutes(start_str, 7 * 60)
    start_hour, start_minute = divmod(start_min, 60)
    next_start = candidate_dt.replace(hour=start_hour, minute=start_minute, second=0, microsecond=0)
    if next_start <= candidate_dt:
        next_start += timedelta(days=1)
    return int(next_start.timestamp()), not in_window_now


class RefreshManager:
    """Coordinates background channel refresh jobs without overloading Bilibili."""

    def __init__(self, storage: Storage, client: BiliClient | None = None) -> None:
        self.storage = storage
        self.client = client or BiliClient()
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._auto_thread: threading.Thread | None = None
        self._shutdown_event = threading.Event()
        self._status: dict[str, Any] = {
            "is_running": False,
            "stop_requested": False,
            "mode": "idle",
            "total": 0,
            "done": 0,
            "success": 0,
            "failed": 0,
            "new_videos": 0,
            "current_uid": "",
            "current_name": "",
            "started_at": 0,
            "finished_at": 0,
            "errors": [],
        }

    def start_auto_scheduler(self) -> None:
        """Start the lightweight background loop for optional scheduled refreshes."""
        if self._auto_thread and self._auto_thread.is_alive():
            return
        self._auto_thread = threading.Thread(
            target=self._auto_loop,
            name="biliviewer-auto-refresh",
            daemon=True,
        )
        self._auto_thread.start()

    def stop_scheduler(self) -> None:
        self._shutdown_event.set()
        self._stop_event.set()

    def _auto_loop(self) -> None:
        while not self._shutdown_event.wait(30):
            try:
                settings = self.storage.get_settings()
                interval_min = int(settings.get("auto_refresh_minutes") or 0)
                if interval_min <= 0:
                    continue
                if settings.get("auto_refresh_window_enabled") == "1":
                    start_str = settings.get("auto_refresh_start") or "07:00"
                    end_str = settings.get("auto_refresh_end") or "23:00"
                    if not is_within_schedule_window(datetime.now(), start_str, end_str):
                        continue
                last_full = int(settings.get("last_full_refresh_at") or 0)
                if time.time() - last_full >= interval_min * 60:
                    self.start_refresh(mode="all", notify_on_new=True)
            except Exception:
                continue

    def _status_snapshot_locked(self) -> dict[str, Any]:
        return {
            **self._status,
            "errors": list(self._status["errors"]),
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return self._status_snapshot_locked()

    def stop_refresh(self) -> bool:
        with self._lock:
            if not self._status["is_running"]:
                return False
            self._status["stop_requested"] = True
            self._stop_event.set()
            return True

    def start_refresh(
        self,
        *,
        uids: list[str] | None = None,
        mode: str = "all",
        stale_minutes: int = 0,
        notify_on_new: bool = False,
    ) -> dict[str, Any]:
        """Start an asynchronous refresh if one is not already running."""
        with self._lock:
            if self._status["is_running"]:
                return {
                    "started": False,
                    "reason": "已有刷新任务正在进行",
                    "status": self._status_snapshot_locked(),
                }

        channels = self.storage.list_channels(enabled_only=True)
        if uids:
            wanted = set(uids)
            targets = [c for c in channels if c["uid"] in wanted]
            mode_label = "single" if len(targets) == 1 else "subset"
        elif stale_minutes > 0:
            cutoff = int(time.time()) - stale_minutes * 60
            targets = [c for c in channels if int(c["last_checked_at"] or 0) < cutoff]
            mode_label = "stale"
        else:
            targets = channels
            mode_label = mode

        with self._lock:
            if self._status["is_running"]:
                return {
                    "started": False,
                    "reason": "已有刷新任务正在进行",
                    "status": self._status_snapshot_locked(),
                }

            self._stop_event.clear()
            self._status = {
                "is_running": True,
                "stop_requested": False,
                "mode": mode_label,
                "total": len(targets),
                "done": 0,
                "success": 0,
                "failed": 0,
                "new_videos": 0,
                "current_uid": "",
                "current_name": "",
                "started_at": int(time.time()),
                "finished_at": 0,
                "errors": [],
            }
            snapshot = self._status_snapshot_locked()

        self._thread = threading.Thread(
            target=self._run_job,
            args=(targets, mode_label == "all", notify_on_new),
            name="biliviewer-refresh",
            daemon=True,
        )
        self._thread.start()
        return {"started": True, "status": snapshot}

    def _run_job(
        self,
        targets: list[dict[str, Any]],
        is_full_refresh: bool,
        notify_on_new: bool = False,
    ) -> None:
        new_items: list[dict[str, Any]] = []
        try:
            for idx, ch in enumerate(targets):
                if self._stop_event.is_set() or self._shutdown_event.is_set():
                    break

                uid = ch["uid"]
                name = ch["name"] or f"UID {uid}"
                with self._lock:
                    self._status["current_uid"] = uid
                    self._status["current_name"] = name

                try:
                    result = self.client.fetch_channel(uid)
                    if not result.ok and result.rate_limited and not self._stop_event.is_set():
                        # Gentle backoff once if Bilibili rate-limits the burst.
                        if self._stop_event.wait(4.0):
                            break
                        result = self.client.fetch_channel(uid)

                    if result.ok and result.channel is not None:
                        added = self.storage.save_channel_fetch(
                            uid,
                            result.channel,
                            result.videos or [],
                            collect_new=new_items if notify_on_new else None,
                        )
                        with self._lock:
                            self._status["success"] += 1
                            self._status["new_videos"] += added
                            self._status["current_name"] = result.channel["name"]
                    else:
                        err_msg = result.error or "未知错误"
                        self.storage.record_channel_error(uid, err_msg)
                        with self._lock:
                            self._status["failed"] += 1
                            self._status["errors"].append(
                                {"uid": uid, "name": name, "error": err_msg}
                            )
                except Exception as exc:
                    err_msg = f"处理异常: {exc}"
                    try:
                        self.storage.record_channel_error(uid, err_msg)
                    except Exception:
                        pass
                    with self._lock:
                        self._status["failed"] += 1
                        self._status["errors"].append(
                            {"uid": uid, "name": name, "error": err_msg}
                        )

                with self._lock:
                    self._status["done"] += 1

                if idx < len(targets) - 1 and not self._stop_event.is_set():
                    delay = random.uniform(0.32, 0.55)
                    if self._stop_event.wait(delay):
                        break

            if is_full_refresh and not self._stop_event.is_set():
                try:
                    self.storage.set_setting("last_full_refresh_at", str(int(time.time())))
                except Exception:
                    pass

            if notify_on_new and new_items and not self._shutdown_event.is_set():
                try:
                    settings = self.storage.get_settings()
                    ok, msg = notify_new_videos(settings, new_items)
                    if ok:
                        print(f"[自动更新] 发现 {len(new_items)} 条新视频，推送完成: {msg}", flush=True)
                    else:
                        print(f"[自动更新] 发现 {len(new_items)} 条新视频，推送失败: {msg}", flush=True)
                except Exception as exc:
                    print(f"[自动更新] 推送异常: {exc}", flush=True)
            elif notify_on_new and not self._shutdown_event.is_set():
                print("[自动更新] 巡检完成，本次无新增未读视频", flush=True)
        finally:
            with self._lock:
                self._status["is_running"] = False
                self._status["current_uid"] = ""
                self._status["current_name"] = ""
                self._status["finished_at"] = int(time.time())
