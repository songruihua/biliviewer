"""Unit and integration tests for BiliViewer."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from auth import AuthManager, SESSION_TTL_SECONDS  # noqa: E402
from bili_client import (  # noqa: E402
    ChannelFetchResult,
    extract_uids_from_text,
    normalize_https,
    parse_duration_seconds,
)
from deploy.setup_npm import find_matching_cert_id  # noqa: E402
from notifier import build_dingtalk_messages, sign_dingtalk_webhook  # noqa: E402
from refresher import (  # noqa: E402
    RefreshManager,
    compute_next_auto_refresh_at,
    is_within_schedule_window,
)
from server import start_server  # noqa: E402
from storage import Storage  # noqa: E402
from version import VERSION  # noqa: E402


class TestParsingHelpers(unittest.TestCase):
    def test_extract_uids_dedupes_and_filters_other_sites(self) -> None:
        raw = """
        https://space.bilibili.com/100001/dynamic
        https://www.youtube.com/@WenhuaMedia/videos
        https://space.bilibili.com/100001/upload/video
        <A HREF="https://space.bilibili.com/100002?spm_id_from=333">UP</A>
        https://www.bilibili.com/v/popular/weekly
        123456
        """
        self.assertEqual(extract_uids_from_text(raw), ["100001", "100002", "123456"])

    def test_normalize_https_and_duration(self) -> None:
        self.assertEqual(normalize_https("http://i0.hdslb.com/a.jpg"), "https://i0.hdslb.com/a.jpg")
        self.assertEqual(normalize_https("//i0.hdslb.com/a.jpg"), "https://i0.hdslb.com/a.jpg")
        self.assertEqual(parse_duration_seconds(125), 125)
        self.assertEqual(parse_duration_seconds(None, "12:34"), 754)
        self.assertEqual(parse_duration_seconds(None, "1:02:03"), 3723)

    def test_find_matching_cert_id(self) -> None:
        certs = [
            {"id": 3, "domain_names": ["vault.invalid"]},
            {"id": 7, "domain_names": ["*.example.com"]},
        ]
        self.assertIsNone(find_matching_cert_id(certs, "b.invalid"))
        self.assertEqual(find_matching_cert_id(certs, "vault.invalid"), 3)
        self.assertEqual(find_matching_cert_id(certs, "b.example.com"), 7)


class TestStorageAndServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        (self.tmp_path / "list.txt").write_text(
            "https://space.bilibili.com/100001\nhttps://space.bilibili.com/100002\n",
            encoding="utf-8",
        )
        (self.tmp_path / "static").mkdir()
        (self.tmp_path / "static" / "index.html").write_text("<h1>OK</h1>", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_initial_sync_cutoff_and_mark_read(self) -> None:
        store = Storage(self.tmp_path / "data" / "test.db", self.tmp_path / "list.txt")
        sync_res = store.sync_from_list_file()
        self.assertEqual(sync_res["imported"], 2)

        now = int(time.time())
        new_unread = store.save_channel_fetch(
            "100001",
            {"name": "木鱼水心", "face": "https://a.jpg", "fans": 100, "sign": "hi"},
            [
                {"bvid": "BV_RECENT", "title": "新视频", "ctime": now - 3600, "duration": 60},
                {"bvid": "BV_OLD", "title": "旧视频", "ctime": now - 10 * 86400, "duration": 120},
            ],
        )
        self.assertEqual(new_unread, 1)

        # Subsequent sync always marks brand-new videos as unread.
        new_unread_2 = store.save_channel_fetch(
            "100001",
            {"name": "木鱼水心", "face": "https://a.jpg", "fans": 100, "sign": "hi"},
            [
                {"bvid": "BV_NEWER", "title": "最新视频", "ctime": now - 100, "duration": 90},
                {"bvid": "BV_RECENT", "title": "新视频", "ctime": now - 3600, "duration": 60},
            ],
        )
        self.assertEqual(new_unread_2, 1)

        unread = store.query_videos(tab="unread")
        self.assertEqual(unread["total"], 2)

        self.assertEqual(store.toggle_star("BV_NEWER"), 1)
        self.assertEqual(store.query_videos(tab="starred")["total"], 1)

        self.assertEqual(store.mark_videos_read(bvids=["BV_NEWER"]), 1)
        self.assertEqual(store.query_videos(tab="unread")["total"], 1)

    def test_http_endpoints(self) -> None:
        server, storage, refresher, auth = start_server(self.tmp_path, host="127.0.0.1", port=0)
        self.assertFalse(auth.enabled)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            now = int(time.time())
            storage.save_channel_fetch(
                "100001",
                {"name": "木鱼水心", "face": "", "fans": 10, "sign": ""},
                [{"bvid": "BV1TEST", "title": "测试标题", "ctime": now - 60, "duration": 42}],
            )

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("<h1>OK</h1>", resp.read().decode("utf-8"))

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state") as resp:
                state_data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(state_data["version"], VERSION)
                self.assertEqual(state_data["total_channels"], 2)
                self.assertEqual(state_data["unread_count"], 1)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/channels/export?format=opml") as resp:
                opml = resp.read().decode("utf-8")
                self.assertIn("https://space.bilibili.com/100001", opml)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/videos/read",
                data=json.dumps({"bvid": "BV1TEST", "is_read": True}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(res["updated"], 1)

            # Save schedule window settings and verify /api/state exposes next_auto_refresh_at
            set_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/settings",
                data=json.dumps(
                    {
                        "auto_refresh_minutes": "60",
                        "auto_refresh_window_enabled": "1",
                        "auto_refresh_start": "07:00",
                        "auto_refresh_end": "23:00",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(set_req) as resp:
                set_res = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(set_res["settings"]["auto_refresh_window_enabled"], "1")
                self.assertEqual(set_res["settings"]["auto_refresh_start"], "07:00")

            # Invalid HH:MM returns 400
            bad_set_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/settings",
                data=json.dumps({"auto_refresh_start": "25:99"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
                urllib.request.urlopen(bad_set_req)
            self.assertEqual(ctx_bad.exception.code, 400)
            ctx_bad.exception.close()

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state") as resp:
                state_data = json.loads(resp.read().decode("utf-8"))
                self.assertIn("next_auto_refresh_at", state_data)
                self.assertIn("auto_refresh_sleeping", state_data)
                self.assertGreater(state_data["next_auto_refresh_at"], 0)
        finally:
            refresher.stop_scheduler()
            server.shutdown()
            server.server_close()


class TestAuthAndProtectedServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        (self.tmp_path / "list.txt").write_text(
            "https://space.bilibili.com/100001\n",
            encoding="utf-8",
        )
        (self.tmp_path / "static").mkdir()
        (self.tmp_path / "static" / "index.html").write_text("<h1>BiliViewer</h1>", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_token_ttl_password_rotation_and_lockout(self) -> None:
        store = Storage(self.tmp_path / "data" / "auth.db", self.tmp_path / "list.txt")
        auth = AuthManager(store, password="secret-password")
        now = 1_700_000_000
        token = auth.create_session_token(now=now)
        self.assertTrue(auth.verify_session_token(token, now=now + 100))
        self.assertTrue(auth.verify_session_token(token, now=now + SESSION_TTL_SECONDS - 1))
        self.assertFalse(auth.verify_session_token(token, now=now + SESSION_TTL_SECONDS + 1))

        # Changing password invalidates existing tokens immediately.
        auth_rotated = AuthManager(store, password="new-password")
        self.assertFalse(auth_rotated.verify_session_token(token, now=now + 100))

        # 5 consecutive failures trigger temporary lockout.
        for i in range(4):
            ok, _, wait = auth.attempt_login("wrong", "1.2.3.4")
            self.assertFalse(ok)
            self.assertEqual(wait, 0)
        ok, _, wait = auth.attempt_login("wrong", "1.2.3.4")
        self.assertFalse(ok)
        self.assertGreater(wait, 0)

    def test_http_auth_flow(self) -> None:
        server, _, refresher, auth = start_server(
            self.tmp_path,
            host="127.0.0.1",
            port=0,
            password="my-pass",
        )
        self.assertTrue(auth.enabled)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # Unauthenticated API call returns 401
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state")
            self.assertEqual(ctx.exception.code, 401)
            ctx.exception.close()

            # Wrong password returns 401
            bad_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/auth/login",
                data=json.dumps({"password": "wrong"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx2:
                urllib.request.urlopen(bad_req)
            self.assertEqual(ctx2.exception.code, 401)
            ctx2.exception.close()

            # Correct password returns 30-day HttpOnly cookie
            good_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/auth/login",
                data=json.dumps({"password": "my-pass"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Forwarded-Proto": "https"},
                method="POST",
            )
            with urllib.request.urlopen(good_req) as resp:
                set_cookie = resp.headers.get("Set-Cookie", "")
                self.assertIn("bv_session=", set_cookie)
                self.assertIn(f"Max-Age={SESSION_TTL_SECONDS}", set_cookie)
                self.assertIn("HttpOnly", set_cookie)
                self.assertIn("Secure", set_cookie)
                cookie_pair = set_cookie.split(";", 1)[0]

            # Authenticated API call succeeds
            auth_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/state",
                headers={"Cookie": cookie_pair},
            )
            with urllib.request.urlopen(auth_req) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(data["total_channels"], 1)
        finally:
            refresher.stop_scheduler()
            server.shutdown()
            server.server_close()


class TestRefreshConcurrency(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        (self.tmp_path / "list.txt").write_text(
            "https://space.bilibili.com/100001\nhttps://space.bilibili.com/100002\n",
            encoding="utf-8",
        )
        self.storage = Storage(self.tmp_path / "data" / "refresh.db", self.tmp_path / "list.txt")
        self.storage.sync_from_list_file()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_concurrent_start_refresh_and_status_do_not_deadlock(self) -> None:
        entered_fetch = threading.Event()
        release_fetch = threading.Event()

        class BlockingClient:
            def fetch_channel(self, uid: str) -> ChannelFetchResult:
                if uid == "100001":
                    entered_fetch.set()
                    release_fetch.wait(timeout=5.0)
                return ChannelFetchResult(
                    uid=uid,
                    ok=True,
                    channel={"uid": uid, "name": f"UP_{uid}", "face": "", "fans": 1, "sign": ""},
                    videos=[],
                )

        refresher = RefreshManager(self.storage, client=BlockingClient())  # type: ignore[arg-type]
        first = refresher.start_refresh(mode="all")
        self.assertTrue(first["started"])
        self.assertTrue(entered_fetch.wait(timeout=2.0), "refresh worker did not start in time")

        results: list[dict] = []
        errors: list[BaseException] = []

        def hammer_concurrent_calls() -> None:
            try:
                res = refresher.start_refresh(mode="all")
                status = refresher.get_status()
                results.append({"start": res, "status": status})
            except BaseException as exc:  # pragma: no cover - failure path
                errors.append(exc)

        callers = [threading.Thread(target=hammer_concurrent_calls) for _ in range(4)]
        for t in callers:
            t.start()
        for t in callers:
            t.join(timeout=2.0)
            self.assertFalse(t.is_alive(), "concurrent start_refresh/get_status deadlocked")

        self.assertEqual(errors, [])
        self.assertEqual(len(results), 4)
        for item in results:
            self.assertFalse(item["start"]["started"])
            self.assertTrue(item["start"]["status"]["is_running"])
            self.assertTrue(item["status"]["is_running"])

        release_fetch.set()
        assert refresher._thread is not None
        refresher._thread.join(timeout=3.0)
        final_status = refresher.get_status()
        self.assertFalse(final_status["is_running"])
        self.assertEqual(final_status["done"], 2)
        self.assertEqual(final_status["success"], 2)

    def test_single_channel_exception_does_not_abort_batch(self) -> None:
        class FlakyClient:
            def fetch_channel(self, uid: str) -> ChannelFetchResult:
                return ChannelFetchResult(
                    uid=uid,
                    ok=True,
                    channel={"uid": uid, "name": f"UP_{uid}", "face": "", "fans": 1, "sign": ""},
                    videos=[],
                )

        orig_save = self.storage.save_channel_fetch

        def flaky_save(uid: str, channel_info: dict, videos: list, collect_new=None) -> int:
            if uid == "100001":
                raise sqlite3.OperationalError("database is locked")
            return orig_save(uid, channel_info, videos, collect_new=collect_new)

        self.storage.save_channel_fetch = flaky_save  # type: ignore[method-assign]
        refresher = RefreshManager(self.storage, client=FlakyClient())  # type: ignore[arg-type]
        res = refresher.start_refresh(mode="all")
        self.assertTrue(res["started"])

        assert refresher._thread is not None
        refresher._thread.join(timeout=3.0)
        status = refresher.get_status()
        self.assertFalse(status["is_running"])
        self.assertEqual(status["done"], 2)
        self.assertEqual(status["failed"], 1)
        self.assertEqual(status["success"], 1)
        ch = self.storage.get_channel("100001")
        assert ch is not None
        self.assertIn("database is locked", ch["last_error"])

    def test_schedule_window_matching_and_next_run(self) -> None:
        # Daytime window 07:00 - 23:00
        self.assertFalse(is_within_schedule_window(datetime(2026, 12, 28, 2, 30), "07:00", "23:00"))
        self.assertTrue(is_within_schedule_window(datetime(2026, 12, 28, 7, 0), "07:00", "23:00"))
        self.assertTrue(is_within_schedule_window(datetime(2026, 12, 28, 22, 59), "07:00", "23:00"))
        self.assertFalse(is_within_schedule_window(datetime(2026, 12, 28, 23, 0), "07:00", "23:00"))

        # Wrap-around window 08:00 - 01:00 (skips 01:00 - 08:00)
        self.assertTrue(is_within_schedule_window(datetime(2026, 12, 28, 0, 30), "08:00", "01:00"))
        self.assertFalse(is_within_schedule_window(datetime(2026, 12, 28, 1, 0), "08:00", "01:00"))
        self.assertFalse(is_within_schedule_window(datetime(2026, 12, 28, 6, 0), "08:00", "01:00"))
        self.assertTrue(is_within_schedule_window(datetime(2026, 12, 28, 8, 0), "08:00", "01:00"))

        # At 02:30 with 07:00-23:00 window, next run should sleep until 07:00 same day
        now_night = int(datetime(2026, 12, 28, 2, 30).timestamp())
        last_full = int(datetime(2026, 12, 27, 22, 10).timestamp())
        next_at, sleeping = compute_next_auto_refresh_at(
            {
                "auto_refresh_minutes": "60",
                "auto_refresh_window_enabled": "1",
                "auto_refresh_start": "07:00",
                "auto_refresh_end": "23:00",
                "last_full_refresh_at": str(last_full),
            },
            now_ts=now_night,
        )
        self.assertTrue(sleeping)
        self.assertEqual(next_at, int(datetime(2026, 12, 28, 7, 0).timestamp()))

        # At 22:30 with 60m interval and last_full 22:10, candidate 23:10 falls outside -> 07:00 next day
        now_late = int(datetime(2026, 12, 28, 22, 30).timestamp())
        last_late = int(datetime(2026, 12, 28, 22, 10).timestamp())
        next_at_2, sleeping_2 = compute_next_auto_refresh_at(
            {
                "auto_refresh_minutes": "60",
                "auto_refresh_window_enabled": "1",
                "auto_refresh_start": "07:00",
                "auto_refresh_end": "23:00",
                "last_full_refresh_at": str(last_late),
            },
            now_ts=now_late,
        )
        self.assertFalse(sleeping_2)
        self.assertEqual(next_at_2, int(datetime(2026, 12, 29, 7, 0).timestamp()))

    def test_dingtalk_signing_and_payloads(self) -> None:
        signed = sign_dingtalk_webhook(
            "https://oapi.dingtalk.com/robot/send?access_token=abc",
            "SECsecret",
            timestamp_ms=1700000000000,
        )
        self.assertIn("timestamp=1700000000000&sign=", signed)
        self.assertEqual(
            sign_dingtalk_webhook("https://oapi.dingtalk.com/robot/send?access_token=abc", ""),
            "https://oapi.dingtalk.com/robot/send?access_token=abc",
        )

        # <= 3 videos -> individual markdown messages with channel & title in notification title
        single_msgs = build_dingtalk_messages(
            [
                {
                    "bvid": "BV1TEST",
                    "uid": "100001",
                    "channel_name": "木鱼水心",
                    "title": "解析经典电影",
                    "duration": 620,
                    "tname": "影视杂谈",
                }
            ]
        )
        self.assertEqual(len(single_msgs), 1)
        self.assertEqual(single_msgs[0]["markdown"]["title"], "木鱼水心：解析经典电影")
        self.assertIn("[B站更新]", single_msgs[0]["markdown"]["text"])
        self.assertIn("BiliViewer", single_msgs[0]["markdown"]["text"])

        # > 3 videos -> merged digest
        many = [
            {
                "bvid": f"BV{i}",
                "uid": "100001",
                "channel_name": "木鱼水心",
                "title": f"视频 {i}",
                "duration": 100,
            }
            for i in range(5)
        ]
        batch_msgs = build_dingtalk_messages(many)
        self.assertEqual(len(batch_msgs), 1)
        self.assertIn("5 个新视频", batch_msgs[0]["markdown"]["title"])

    def test_auto_refresh_triggers_notifier_only_when_notify_on_new(self) -> None:
        import refresher as refresher_mod

        now = int(time.time())

        class NewVideoClient:
            def fetch_channel(self, uid: str) -> ChannelFetchResult:
                return ChannelFetchResult(
                    uid=uid,
                    ok=True,
                    channel={"uid": uid, "name": f"UP_{uid}", "face": "", "fans": 1, "sign": ""},
                    videos=[
                        {
                            "bvid": f"BV_NEW_{uid}",
                            "title": f"新投稿_{uid}",
                            "ctime": now - 60,
                            "duration": 90,
                        }
                    ],
                )

        sent_batches: list[list[dict]] = []
        orig_notify = refresher_mod.notify_new_videos
        refresher_mod.notify_new_videos = lambda settings, vids: sent_batches.append(list(vids)) or (True, "ok")  # type: ignore[assignment]
        try:
            rm = RefreshManager(self.storage, client=NewVideoClient())  # type: ignore[arg-type]
            # Manual refresh should NOT trigger push notifications
            rm.start_refresh(uids=["100001"], notify_on_new=False)
            assert rm._thread is not None
            rm._thread.join(timeout=3.0)
            self.assertEqual(sent_batches, [])

            # Auto refresh SHOULD pass newly discovered videos to notifier
            rm.start_refresh(uids=["100002"], notify_on_new=True)
            assert rm._thread is not None
            rm._thread.join(timeout=3.0)
            self.assertEqual(len(sent_batches), 1)
            self.assertEqual(sent_batches[0][0]["bvid"], "BV_NEW_100002")
            self.assertEqual(sent_batches[0][0]["channel_name"], "UP_100002")
        finally:
            refresher_mod.notify_new_videos = orig_notify


if __name__ == "__main__":
    unittest.main()
