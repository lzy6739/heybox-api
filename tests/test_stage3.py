"""Offline unit tests for heybox-api Stage 3."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from heybox_lib import client as client_mod, formatters


class TestClientStage3(unittest.TestCase):
    def test_get_game_detail_auto_fallback_and_explicit(self) -> None:
        cli = client_mod.HeyboxClient(min_interval=0)
        calls: list[tuple[str, dict]] = []

        def fake_get_json(path, params=None, rnd=None):
            calls.append((path, params or {}))
            if path == "/game/get_game_detail/":
                return {"status": "ok", "result": {}}
            if path == "/game/console/get_game_detail/":
                return {"status": "ok", "result": {"name": "异度神剑2", "appid": 900000091}}
            raise AssertionError(f"Unexpected call: {path}")

        with mock.patch.object(cli, "get_json", side_effect=fake_get_json):
            data = cli.get_game_detail(900000091, platform="auto")
        self.assertEqual(data["result"]["name"], "异度神剑2")
        self.assertEqual(
            [c[0] for c in calls],
            ["/game/get_game_detail/", "/game/console/get_game_detail/"],
        )

        calls.clear()
        with mock.patch.object(cli, "get_json", side_effect=fake_get_json):
            cli.get_game_detail(900000091, platform="console")
        self.assertEqual([c[0] for c in calls], ["/game/console/get_game_detail/"])

    def test_get_game_detail_fallback_on_api_error_not_auth(self) -> None:
        cli = client_mod.HeyboxClient(min_interval=0)
        with mock.patch.object(
            cli,
            "get_json",
            side_effect=[
                client_mod.HeyboxAPIError("api_error", 4, "not pc"),
                {"status": "ok", "result": {"name": "Console Game"}},
            ],
        ):
            data = cli.get_game_detail(123, platform="auto")
        self.assertEqual(data["result"]["name"], "Console Game")

        with mock.patch.object(
            cli,
            "get_json",
            side_effect=client_mod.HeyboxAPIError("auth_required", 2, "login"),
        ):
            with self.assertRaises(client_mod.HeyboxAPIError) as ctx:
                cli.get_game_detail(123, platform="auto")
        self.assertEqual(ctx.exception.kind, "auth_required")

    def test_topic_reviews_user_posts_params(self) -> None:
        cli = client_mod.HeyboxClient(min_interval=0)
        with mock.patch.object(cli, "get_json", return_value={"status": "ok", "result": {}}) as m:
            cli.get_topic_feeds("568547", offset=10, limit=5, sort_filter="new")
            cli.get_game_reviews("2358720", offset=0, limit=3, sort="hot")
            cli.get_user_posts("10001", offset=0, limit=4)

        self.assertEqual(m.call_args_list[0].args[0], "/bbs/app/topic/feeds")
        self.assertEqual(m.call_args_list[0].args[1]["topic_id"], "568547")
        self.assertEqual(m.call_args_list[0].args[1]["sort_filter"], "new")
        self.assertEqual(m.call_args_list[1].args[0], "/bbs/app/link/game/comments")
        self.assertEqual(m.call_args_list[1].args[1]["appid"], "2358720")
        self.assertEqual(m.call_args_list[2].args[0], "/bbs/app/profile/user/link/list_v2")
        self.assertEqual(m.call_args_list[2].args[1]["userid"], "10001")

    def _mock_img_resp(self, content_type: str, data: bytes) -> mock.MagicMock:
        resp = mock.MagicMock()
        resp.headers = {"Content-Type": content_type}
        resp.read.return_value = data
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    def test_download_image_guards_and_overwrite(self) -> None:
        cli = client_mod.HeyboxClient(min_interval=0)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "pics"
            with mock.patch.object(
                cli._opener,
                "open",
                return_value=self._mock_img_resp("image/jpeg", b"\xff\xd8\xffDATA"),
            ):
                r1 = cli.download_image("https://img.example.com/a/b.png", dest, index=1)
            self.assertFalse(r1["skipped"])
            self.assertEqual(Path(r1["path"]).name, "pic_01.jpg")
            self.assertEqual(Path(r1["path"]).read_bytes(), b"\xff\xd8\xffDATA")

            # Existing file skipped when overwrite=False
            with mock.patch.object(
                cli._opener,
                "open",
                return_value=self._mock_img_resp("image/jpeg", b"NEWDATA"),
            ):
                r2 = cli.download_image("https://img.example.com/a/b.png", dest, index=1, overwrite=False)
                self.assertTrue(r2["skipped"])
                self.assertEqual(Path(r2["path"]).read_bytes(), b"\xff\xd8\xffDATA")

            # Overwritten when overwrite=True
            with mock.patch.object(
                cli._opener,
                "open",
                return_value=self._mock_img_resp("image/jpeg", b"NEWDATA"),
            ):
                r3 = cli.download_image("https://img.example.com/a/b.png", dest, index=1, overwrite=True)
                self.assertFalse(r3["skipped"])
                self.assertEqual(Path(r3["path"]).read_bytes(), b"NEWDATA")

            # Reject non-image response
            with mock.patch.object(
                cli._opener,
                "open",
                return_value=self._mock_img_resp("text/html; charset=utf-8", b"<html>bad</html>"),
            ):
                with self.assertRaises(client_mod.HeyboxAPIError):
                    cli.download_image("https://img.example.com/page", dest, index=2)

            # Enforce max_bytes
            with mock.patch.object(
                cli._opener,
                "open",
                return_value=self._mock_img_resp("image/png", b"X" * 100),
            ):
                with self.assertRaises(client_mod.HeyboxAPIError):
                    cli.download_image("https://img.example.com/big.png", dest, index=3, max_bytes=50)


class TestFormattersStage3(unittest.TestCase):
    def test_post_links_and_string_timestamps(self) -> None:
        now = 1_800_000_000
        payload = {
            "post_links": [
                {"linkid": 11, "title": "近期帖", "modify_at": str(now - 3600)},
                {"linkid": 12, "title": "旧帖", "modify_at": str(now - 20 * 86400)},
            ]
        }
        items = formatters.normalize_feed_list(payload, days=7, now=now)
        self.assertEqual([i["link_id"] for i in items], ["11"])
        self.assertTrue(items[0]["published_at"])

    def test_normalize_game_reviews(self) -> None:
        now = 1_800_000_000
        payload = {
            "links": [
                {
                    "linkid": 90001,
                    "user": {"userid": "10002", "username": "PlayerA"},
                    "score": 5,
                    "up": 409,
                    "comment_num": 195,
                    "create_at": now - 86400,
                    "description": "<p>推荐 <b>MOD</b> 补丁</p>",
                    "multidimensional_score": [
                        {"dimension_name": "故事剧情", "user_star": 5},
                        {"dimension_name": "视觉画面", "user_star": 4},
                    ],
                },
                {
                    "linkid": 222,
                    "create_at": now - 30 * 86400,
                    "description": "老评测",
                },
            ]
        }
        reviews = formatters.normalize_game_reviews(payload, days=7, now=now)
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]["score"], 5)
        self.assertEqual(reviews[0]["description"], "推荐 MOD 补丁")
        self.assertEqual(reviews[0]["dimensions"][0], {"name": "故事剧情", "star": 5})
        text = formatters.render_game_reviews(reviews, appid="2358720")
        self.assertIn("5星", text)
        self.assertIn("故事剧情:5", text)
        self.assertIn("90001", text)


if __name__ == "__main__":
    unittest.main()
