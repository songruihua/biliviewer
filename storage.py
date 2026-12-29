"""SQLite persistence layer for BiliViewer channels, videos, and settings."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from bili_client import extract_uids_from_text

DEFAULT_INITIAL_UNREAD_HOURS = 72


class Storage:
    """Thread-safe SQLite store for channels, videos, and dashboard preferences."""

    def __init__(self, db_path: Path, list_path: Path | None = None) -> None:
        self.db_path = db_path
        self.list_path = list_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA foreign_keys = ON")
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS channels (
                    uid TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '',
                    face TEXT NOT NULL DEFAULT '',
                    fans INTEGER NOT NULL DEFAULT 0,
                    sign TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT '默认',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    last_checked_at INTEGER NOT NULL DEFAULT 0,
                    last_video_ctime INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS videos (
                    bvid TEXT PRIMARY KEY,
                    uid TEXT NOT NULL,
                    aid TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    cover TEXT NOT NULL DEFAULT '',
                    duration INTEGER NOT NULL DEFAULT 0,
                    play INTEGER NOT NULL DEFAULT 0,
                    danmaku INTEGER NOT NULL DEFAULT 0,
                    ctime INTEGER NOT NULL DEFAULT 0,
                    tname TEXT NOT NULL DEFAULT '',
                    is_cooperation INTEGER NOT NULL DEFAULT 0,
                    is_ugcpay INTEGER NOT NULL DEFAULT 0,
                    is_read INTEGER NOT NULL DEFAULT 0,
                    is_starred INTEGER NOT NULL DEFAULT 0,
                    first_seen_at INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY (uid) REFERENCES channels(uid) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_videos_uid_ctime ON videos(uid, ctime DESC);
                CREATE INDEX IF NOT EXISTS idx_videos_read_ctime ON videos(is_read, ctime DESC);
                CREATE INDEX IF NOT EXISTS idx_videos_ctime ON videos(ctime DESC);

                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            defaults = {
                "last_full_refresh_at": "0",
                "initial_unread_hours": str(DEFAULT_INITIAL_UNREAD_HOURS),
                "auto_refresh_minutes": "0",
                "auto_refresh_window_enabled": "0",
                "auto_refresh_start": "07:00",
                "auto_refresh_end": "23:00",
                "auto_mark_read_on_open": "1",
                "dingtalk_enabled": "0",
                "dingtalk_webhook": "",
                "dingtalk_secret": "",
                "browser_notify_enabled": "0",
            }
            for key, value in defaults.items():
                conn.execute(
                    "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                    (key, value),
                )

    def sync_from_list_file(self) -> dict[str, int]:
        """Import any new UIDs from list.txt into the database without overwriting metadata."""
        if not self.list_path or not self.list_path.exists():
            return {"imported": 0, "total_in_file": 0}
        text = self.list_path.read_text(encoding="utf-8", errors="ignore")
        uids = extract_uids_from_text(text)
        imported = self.add_channels(uids)
        return {"imported": imported, "total_in_file": len(uids)}

    def export_to_list_file(self) -> None:
        """Write current channels back to list.txt in canonical URL form."""
        if not self.list_path:
            return
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT uid FROM channels ORDER BY sort_order ASC, created_at ASC, uid ASC"
            ).fetchall()
        lines = [f"https://space.bilibili.com/{row['uid']}\n" for row in rows]
        self.list_path.write_text("".join(lines), encoding="utf-8")

    def add_channels(self, uids: list[str], category: str = "默认") -> int:
        """Insert channels if missing and return the number of newly added channels."""
        if not uids:
            return 0
        now = int(time.time())
        added = 0
        with self._conn() as conn:
            row = conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS m FROM channels").fetchone()
            next_order = int(row["m"]) + 1
            for uid in uids:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO channels
                    (uid, name, category, sort_order, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (uid, f"UID {uid}", category.strip() or "默认", next_order, now),
                )
                if cur.rowcount > 0:
                    added += 1
                    next_order += 1
        return added

    def get_channel(self, uid: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM channels WHERE uid = ?", (uid,)).fetchone()
            return dict(row) if row else None

    def list_channels(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        """List channels enriched with unread and total video counts."""
        where = "WHERE c.enabled = 1" if enabled_only else ""
        sql = f"""
            SELECT
                c.*,
                COALESCE(SUM(CASE WHEN v.is_read = 0 THEN 1 ELSE 0 END), 0) AS unread_count,
                COUNT(v.bvid) AS video_count
            FROM channels c
            LEFT JOIN videos v ON v.uid = c.uid
            {where}
            GROUP BY c.uid
            ORDER BY
                c.pinned DESC,
                unread_count DESC,
                c.last_video_ctime DESC,
                c.sort_order ASC
        """
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def update_channel(
        self,
        uid: str,
        *,
        category: str | None = None,
        pinned: int | None = None,
        enabled: int | None = None,
    ) -> bool:
        updates: list[str] = []
        params: list[Any] = []
        if category is not None:
            updates.append("category = ?")
            params.append(category.strip() or "默认")
        if pinned is not None:
            updates.append("pinned = ?")
            params.append(1 if pinned else 0)
        if enabled is not None:
            updates.append("enabled = ?")
            params.append(1 if enabled else 0)
        if not updates:
            return False
        params.append(uid)
        with self._conn() as conn:
            cur = conn.execute(
                f"UPDATE channels SET {', '.join(updates)} WHERE uid = ?",
                params,
            )
            return cur.rowcount > 0

    def delete_channel(self, uid: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM channels WHERE uid = ?", (uid,))
            deleted = cur.rowcount > 0
        if deleted:
            self.export_to_list_file()
        return deleted

    def record_channel_error(self, uid: str, error: str) -> None:
        now = int(time.time())
        with self._conn() as conn:
            conn.execute(
                "UPDATE channels SET last_checked_at = ?, last_error = ? WHERE uid = ?",
                (now, error[:300], uid),
            )

    def save_channel_fetch(
        self,
        uid: str,
        channel_info: dict[str, Any],
        videos: list[dict[str, Any]],
        collect_new: list[dict[str, Any]] | None = None,
    ) -> int:
        """Persist fetched channel metadata and videos, returning count of new unread videos."""
        now = int(time.time())
        new_unread = 0
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT last_checked_at FROM channels WHERE uid = ?",
                (uid,),
            ).fetchone()
            is_first_sync = existing is None or int(existing["last_checked_at"]) == 0
            cutoff_hours_row = conn.execute(
                "SELECT value FROM meta WHERE key = 'initial_unread_hours'"
            ).fetchone()
            cutoff_hours = int(cutoff_hours_row["value"]) if cutoff_hours_row else DEFAULT_INITIAL_UNREAD_HOURS
            initial_unread_cutoff = now - cutoff_hours * 3600

            max_ctime = max((int(v.get("ctime") or 0) for v in videos), default=0)
            conn.execute(
                """
                UPDATE channels
                SET name = ?, face = ?, fans = ?, sign = ?,
                    last_checked_at = ?,
                    last_video_ctime = CASE WHEN ? > last_video_ctime THEN ? ELSE last_video_ctime END,
                    last_error = ''
                WHERE uid = ?
                """,
                (
                    channel_info["name"],
                    channel_info.get("face", ""),
                    int(channel_info.get("fans") or 0),
                    channel_info.get("sign", ""),
                    now,
                    max_ctime,
                    max_ctime,
                    uid,
                ),
            )

            for video in videos:
                bvid = video["bvid"]
                row = conn.execute(
                    "SELECT bvid FROM videos WHERE bvid = ?",
                    (bvid,),
                ).fetchone()
                if row:
                    conn.execute(
                        """
                        UPDATE videos
                        SET title = ?, cover = ?, duration = ?, play = ?, danmaku = ?,
                            tname = ?, is_cooperation = ?, is_ugcpay = ?
                        WHERE bvid = ?
                        """,
                        (
                            video["title"],
                            video.get("cover", ""),
                            int(video.get("duration") or 0),
                            int(video.get("play") or 0),
                            int(video.get("danmaku") or 0),
                            video.get("tname", ""),
                            int(video.get("is_cooperation") or 0),
                            int(video.get("is_ugcpay") or 0),
                            bvid,
                        ),
                    )
                else:
                    ctime = int(video.get("ctime") or 0)
                    # On initial import, treat older archive entries as already read
                    # so 96 channels do not flood the unread inbox with thousands of old videos.
                    default_read = 1 if (is_first_sync and ctime < initial_unread_cutoff) else 0
                    conn.execute(
                        """
                        INSERT INTO videos (
                            bvid, uid, aid, title, cover, duration, play, danmaku,
                            ctime, tname, is_cooperation, is_ugcpay,
                            is_read, is_starred, first_seen_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                        """,
                        (
                            bvid,
                            uid,
                            video.get("aid", ""),
                            video["title"],
                            video.get("cover", ""),
                            int(video.get("duration") or 0),
                            int(video.get("play") or 0),
                            int(video.get("danmaku") or 0),
                            ctime,
                            video.get("tname", ""),
                            int(video.get("is_cooperation") or 0),
                            int(video.get("is_ugcpay") or 0),
                            default_read,
                            now,
                        ),
                    )
                    if default_read == 0:
                        new_unread += 1
                        if collect_new is not None:
                            collect_new.append(
                                {
                                    "bvid": bvid,
                                    "uid": uid,
                                    "channel_name": channel_info["name"],
                                    "title": video["title"],
                                    "duration": int(video.get("duration") or 0),
                                    "tname": video.get("tname", ""),
                                    "ctime": ctime,
                                }
                            )
        return new_unread

    def query_videos(
        self,
        *,
        tab: str = "unread",
        uid: str = "",
        category: str = "",
        query: str = "",
        hours: int = 0,
        limit: int = 120,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Query videos with filtering and channel metadata joined."""
        clauses: list[str] = ["c.enabled = 1"]
        params: list[Any] = []

        if tab == "unread":
            clauses.append("v.is_read = 0")
        elif tab == "starred":
            clauses.append("v.is_starred = 1")
        elif tab == "24h":
            clauses.append("v.ctime >= ?")
            params.append(int(time.time()) - 24 * 3600)
        elif tab == "72h":
            clauses.append("v.ctime >= ?")
            params.append(int(time.time()) - 72 * 3600)

        if hours > 0:
            clauses.append("v.ctime >= ?")
            params.append(int(time.time()) - hours * 3600)

        if uid:
            clauses.append("v.uid = ?")
            params.append(uid)

        if category and category != "全部":
            clauses.append("c.category = ?")
            params.append(category)

        if query:
            like = f"%{query.strip()}%"
            clauses.append("(v.title LIKE ? OR c.name LIKE ? OR v.tname LIKE ?)")
            params.extend([like, like, like])

        where_sql = " AND ".join(clauses)
        with self._conn() as conn:
            total = int(
                conn.execute(
                    f"""
                    SELECT COUNT(*) AS cnt
                    FROM videos v
                    JOIN channels c ON c.uid = v.uid
                    WHERE {where_sql}
                    """,
                    params,
                ).fetchone()["cnt"]
            )
            rows = conn.execute(
                f"""
                SELECT
                    v.*,
                    c.name AS channel_name,
                    c.face AS channel_face,
                    c.category AS channel_category,
                    c.pinned AS channel_pinned
                FROM videos v
                JOIN channels c ON c.uid = v.uid
                WHERE {where_sql}
                ORDER BY v.ctime DESC, v.first_seen_at DESC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

        return {
            "total": total,
            "items": [dict(r) for r in rows],
        }

    def mark_videos_read(
        self,
        *,
        bvids: list[str] | None = None,
        uid: str = "",
        category: str = "",
        mark_all: bool = False,
        is_read: int = 1,
    ) -> int:
        """Mark specific videos, a channel's videos, a category, or all videos read/unread."""
        target = 1 if is_read else 0
        with self._conn() as conn:
            if bvids:
                placeholders = ",".join("?" for _ in bvids)
                cur = conn.execute(
                    f"UPDATE videos SET is_read = ? WHERE bvid IN ({placeholders})",
                    [target, *bvids],
                )
                return cur.rowcount
            if uid:
                cur = conn.execute(
                    "UPDATE videos SET is_read = ? WHERE uid = ? AND is_read != ?",
                    (target, uid, target),
                )
                return cur.rowcount
            if category and category != "全部":
                cur = conn.execute(
                    """
                    UPDATE videos SET is_read = ?
                    WHERE is_read != ?
                      AND uid IN (SELECT uid FROM channels WHERE category = ?)
                    """,
                    (target, target, category),
                )
                return cur.rowcount
            if mark_all:
                cur = conn.execute(
                    "UPDATE videos SET is_read = ? WHERE is_read != ?",
                    (target, target),
                )
                return cur.rowcount
        return 0

    def toggle_star(self, bvid: str, starred: bool | None = None) -> int | None:
        """Set or toggle star status for a video and return the new state."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT is_starred FROM videos WHERE bvid = ?",
                (bvid,),
            ).fetchone()
            if not row:
                return None
            new_val = (1 if starred else 0) if starred is not None else (0 if row["is_starred"] else 1)
            conn.execute("UPDATE videos SET is_starred = ? WHERE bvid = ?", (new_val, bvid))
            return new_val

    def get_settings(self) -> dict[str, str]:
        with self._conn() as conn:
            rows = conn.execute("SELECT key, value FROM meta").fetchall()
            return {r["key"]: r["value"] for r in rows}

    def set_setting(self, key: str, value: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )

    def get_summary(self) -> dict[str, Any]:
        """Return aggregate dashboard counts and categories."""
        now = int(time.time())
        with self._conn() as conn:
            counts = conn.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM channels WHERE enabled = 1) AS enabled_channels,
                    (SELECT COUNT(*) FROM channels) AS total_channels,
                    (SELECT COUNT(*) FROM channels WHERE enabled = 1 AND last_error != '') AS error_channels,
                    (SELECT COUNT(*) FROM videos v JOIN channels c ON c.uid = v.uid WHERE c.enabled = 1 AND v.is_read = 0) AS unread_count,
                    (SELECT COUNT(*) FROM videos v JOIN channels c ON c.uid = v.uid WHERE c.enabled = 1 AND v.is_starred = 1) AS starred_count,
                    (SELECT COUNT(*) FROM videos v JOIN channels c ON c.uid = v.uid WHERE c.enabled = 1 AND v.ctime >= ?) AS count_24h,
                    (SELECT COUNT(*) FROM videos v JOIN channels c ON c.uid = v.uid WHERE c.enabled = 1 AND v.ctime >= ?) AS count_72h,
                    (SELECT COUNT(*) FROM videos v JOIN channels c ON c.uid = v.uid WHERE c.enabled = 1) AS total_videos
                """,
                (now - 24 * 3600, now - 72 * 3600),
            ).fetchone()
            cat_rows = conn.execute(
                """
                SELECT
                    c.category,
                    COUNT(DISTINCT c.uid) AS channel_count,
                    COALESCE(SUM(CASE WHEN v.is_read = 0 THEN 1 ELSE 0 END), 0) AS unread_count
                FROM channels c
                LEFT JOIN videos v ON v.uid = c.uid
                WHERE c.enabled = 1
                GROUP BY c.category
                ORDER BY unread_count DESC, channel_count DESC, c.category ASC
                """
            ).fetchall()
        settings = self.get_settings()
        return {
            **dict(counts),
            "categories": [dict(r) for r in cat_rows],
            "settings": settings,
        }
