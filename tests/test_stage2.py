"""Offline unit tests for heybox-api Stage 2."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from heybox_lib import browser_login, client as client_mod, formatters, session


class TestSession(unittest.TestCase):
    def test_save_load_clear_and_mode_0600(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".heybox_session.json"
            cookie = "pkey=SECRET123; heybox_id=987654; nickname=%u6D4B%u8BD5%u73A9%u5BB6; pkey=DUP"
            rec = session.save_session(path, cookie)
            self.assertEqual(rec["heybox_id"], "987654")
            self.assertEqual(rec["nickname"], "测试玩家")
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o600)

            loaded = session.load_session(path)
            assert loaded is not None
            self.assertEqual(loaded["heybox_id"], "987654")
            self.assertEqual(loaded["nickname"], "测试玩家")
            self.assertEqual(loaded["cookie"].count("pkey="), 1)

            # Simulate legacy stored %uXXXX nickname
            raw = json.loads(path.read_text(encoding="utf-8"))
            raw["nickname"] = "%u6D4B%u8BD5%u73A9%u5BB6"
            path.write_text(json.dumps(raw), encoding="utf-8")
            reloaded = session.load_session(path)
            assert reloaded is not None
            self.assertEqual(reloaded["nickname"], "测试玩家")

            self.assertTrue(session.clear_session(path))
            self.assertFalse(session.clear_session(path))
            self.assertIsNone(session.load_session(path))

    def test_rejects_missing_pkey(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".heybox_session.json"
            with self.assertRaises(ValueError):
                session.save_session(path, "heybox_id=12345; foo=bar")
            self.assertFalse(path.exists())


class TestBrowserLogin(unittest.TestCase):
    def test_ws_frame_roundtrip(self) -> None:
        payload = json.dumps({"id": 1, "method": "Storage.getCookies"}).encode("utf-8")
        frame = browser_login._encode_client_frame(payload, opcode=0x1)
        fin, opcode, decoded, rest = browser_login._decode_frame_from_bytes(frame)
        self.assertTrue(fin)
        self.assertEqual(opcode, 0x1)
        self.assertEqual(decoded, payload)
        self.assertEqual(rest, b"")

    def test_filter_cookies_and_login_complete(self) -> None:
        raw = [
            {"domain": ".xiaoheihe.cn", "name": "pkey", "value": "P123"},
            {"domain": "www.xiaoheihe.cn", "name": "heybox_id", "value": "42"},
            {"domain": "www.xiaoheihe.cn", "name": "x_xhh_tokenid", "value": "TOK"},
            {"domain": ".xiaoheihe.cn", "name": "empty", "value": "deleted"},
            {"domain": ".example.com", "name": "other", "value": "skip"},
        ]
        cookie_str, cmap = browser_login.filter_heybox_cookies(raw)
        self.assertIn("pkey=P123", cookie_str)
        self.assertIn("x_xhh_tokenid=TOK", cookie_str)
        self.assertNotIn("other=", cookie_str)
        self.assertNotIn("empty=", cookie_str)
        self.assertTrue(browser_login.is_login_complete(cmap))
        self.assertFalse(browser_login.is_login_complete({"pkey": "P123", "heybox_id": "0"}))
        self.assertFalse(browser_login.is_login_complete({"heybox_id": "42"}))


class TestClientStage2(unittest.TestCase):
    def _mock_response(self, payload: dict) -> mock.MagicMock:
        raw = json.dumps(payload).encode("utf-8")
        resp = mock.MagicMock()
        resp.read.return_value = raw
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    def test_cookie_header_and_query_params(self) -> None:
        cli = client_mod.HeyboxClient(
            cookie="pkey=SECRETPKEY; heybox_id=55555; x_xhh_tokenid=TOK",
            min_interval=0,
        )
        captured: list = []

        def fake_open(req, timeout=15):
            captured.append(req)
            return self._mock_response({"status": "ok", "result": {}})

        with mock.patch.object(cli._opener, "open", side_effect=fake_open):
            cli.search("黑神话", search_type="link", time_range="week", offset=0, limit=10)
            cli.get_link_tree(12345, page=2, limit=15, owner_only=True)
            cli.get_sub_comments(999, lastval="888")

        self.assertEqual(len(captured), 3)
        for req in captured:
            self.assertIn("pkey=SECRETPKEY", req.get_header("Cookie"))

        q_search = urllib.parse.parse_qs(urllib.parse.urlparse(captured[0].full_url).query)
        self.assertEqual(q_search["heybox_id"], ["55555"])
        self.assertEqual(q_search["q"], ["黑神话"])
        self.assertEqual(q_search["search_type"], ["link"])
        self.assertEqual(q_search["time_range"], ["week"])
        self.assertEqual(q_search["is_pull_down"], ["0"])

        q_tree = urllib.parse.parse_qs(urllib.parse.urlparse(captured[1].full_url).query)
        self.assertEqual(q_tree["link_id"], ["12345"])
        self.assertEqual(q_tree["page"], ["2"])
        self.assertEqual(q_tree["is_first"], ["0"])
        self.assertEqual(q_tree["owner_only"], ["1"])

        q_sub = urllib.parse.parse_qs(urllib.parse.urlparse(captured[2].full_url).query)
        self.assertEqual(q_sub["root_comment_id"], ["999"])
        self.assertEqual(q_sub["lastval"], ["888"])

    def test_verify_session_unwrapped_permission_never_leaks_pkey(self) -> None:
        cli = client_mod.HeyboxClient(
            cookie="pkey=TOPSECRET; heybox_id=55555; x_xhh_tokenid=TOK",
            min_interval=0,
        )

        with (
            mock.patch.object(cli, "get_text", return_value='{"bbs_basic_permission": 1, "post_comment_permission": 1}'),
            mock.patch.object(
                cli,
                "get_json",
                return_value={"status": "ok", "result": {"account_detail": {"username": "测试玩家"}}},
            ),
        ):
            status = cli.verify_session()
        self.assertTrue(status["valid"])
        self.assertEqual(status["nickname"], "测试玩家")
        self.assertTrue(status["has_xhh_tokenid"])
        self.assertNotIn("TOPSECRET", json.dumps(status))


class TestFormattersStage2(unittest.TestCase):
    def test_parse_link_body_json_blocks_and_urls(self) -> None:
        raw_link = {
            "linkid": 777,
            "title": "攻略帖",
            "text": json.dumps(
                [
                    {"type": "text", "text": "第一段参考 https://example.com/guide"},
                    {"type": "img", "url": "https://img.example.com/1.png", "desc": "配置图"},
                    {"type": "video", "url": "https://vid.example.com/v.mp4"},
                ],
                ensure_ascii=False,
            ),
            "imgs": ["https://img.example.com/1.png", "https://img.example.com/2.png"],
            "user": {"userid": 10, "username": "楼主"},
            "create_at": 1700000000,
        }
        detail = formatters.normalize_link_detail({"link": raw_link})
        self.assertIn("第一段参考", detail["body"])
        self.assertIn("[图片说明] 配置图", detail["body"])
        self.assertIn("[视频]", detail["body"])
        self.assertEqual(detail["imgs"], ["https://img.example.com/1.png", "https://img.example.com/2.png"])
        self.assertIn("https://example.com/guide", detail["external_links"])

    def test_parse_web_view_html_strictly_post_content(self) -> None:
        html_doc = (
            '<html><body>'
            '<div class="author-wrap"><img src="https://img.example.com/avatar.webp"></div>'
            '<div class="article-content" id="post-content">'
            '<p>第一段 <a href="https://example.com/mod">MOD链接</a></p>'
            '<p><img data-original="https://img.example.com/body1.jpg" src="data:image/gif;base64,AA"/></p>'
            '<script>var secret = "ignore";</script>'
            '<p>第二段 https://example.com/guide</p>'
            '</div>'
            '<img src="https://img.example.com/footer.png">'
            '</body></html>'
        )
        body, imgs, links = formatters.parse_web_view_html(html_doc)
        self.assertIn("第一段 MOD链接", body)
        self.assertIn("第二段 https://example.com/guide", body)
        self.assertNotIn("ignore", body)
        self.assertEqual(imgs, ["https://img.example.com/body1.jpg"])
        self.assertEqual(links, ["https://example.com/mod", "https://example.com/guide"])

    def test_grouped_comments_and_search_normalization(self) -> None:
        tree_res = {
            "comments": [
                {
                    "comment": [
                        {
                            "commentid": "c1",
                            "text": "主评",
                            "user": {"userid": 1, "username": "甲"},
                            "up": 5,
                            "is_link_owner": 1,
                            "child_num": 3,
                            "has_more": 1,
                            "ip_location": "浙江",
                        },
                        {"commentid": "s1", "text": "回复1", "user": {"userid": 2, "username": "乙"}},
                    ],
                }
            ]
        }
        groups = formatters.normalize_comment_groups(tree_res)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["comment_id"], "c1")
        self.assertTrue(groups[0]["is_author"])
        self.assertEqual(groups[0]["ip_location"], "浙江")
        self.assertEqual(len(groups[0]["sub_comments"]), 1)
        self.assertEqual(groups[0]["sub_comment_total"], 3)
        self.assertTrue(groups[0]["has_more_subs"])
        self.assertEqual(groups[0]["last_sub_id"], "s1")

        now = 1_800_000_000
        search_res = {
            "items": [
                {"type": "filter_tag", "info": {"filter_tags": []}},
                {"type": "space", "info": {"height": 8}},
                {"type": "header", "info": {"name": "相关游戏"}},
                {"type": "banners", "info": {"banners": []}},
                {"type": "relevant_search", "info": {"items": []}},
                {
                    "type": "new_game_list",
                    "info": {"game_list": [{"steam_appid": 2358720, "name": "<em>黑神话</em>：悟空", "score": "9.8"}]},
                },
                {
                    "type": "topic",
                    "info": {"topic": {"topic_id": 568547, "name": "黑神话：悟空"}},
                },
                {"type": "link", "info": {"linkid": 1, "title": "<em>新帖</em>攻略", "create_at": now - 1000}},
                {"type": "link", "info": {"linkid": 2, "title": "旧帖", "create_at": now - 20 * 86400}},
                {"type": "user", "info": {"userid": 99, "username": "玩家A", "level": 12}},
            ],
            "has_more": True,
        }
        parsed = formatters.normalize_search_result(search_res, days=7, now=now)
        self.assertTrue(parsed["has_more"])
        self.assertEqual([i["item_type"] for i in parsed["items"]], ["game", "topic", "link", "user"])
        self.assertEqual(parsed["items"][0]["name"], "黑神话：悟空")
        self.assertEqual(parsed["items"][1]["topic_id"], 568547)
        self.assertEqual(parsed["items"][2]["title"], "新帖攻略")

    def test_build_thread_payload_and_render_md(self) -> None:
        fake_client = mock.MagicMock()
        fake_client.get_link_web_view.return_value = (
            '<div id="post-content"><p>完整HTML正文</p>'
            '<img data-original="https://img.example.com/full.jpg"/></div>'
        )
        fake_client.get_link_tree.side_effect = [
            {
                "status": "ok",
                "result": {
                    "link": {"linkid": 55, "title": "测试主帖", "description": "摘要", "user": {"username": "作者"}},
                    "comments": [
                        {
                            "comment": [
                                {"commentid": "c1", "text": "一楼", "child_num": 2, "has_more": 1, "user": {"username": "路人"}},
                                {"commentid": "s1", "text": "楼中楼1", "user": {"username": "乙"}},
                            ],
                        }
                    ],
                },
            },
            {
                "status": "ok",
                "result": {
                    "comments": [
                        {"comment": [{"commentid": "o1", "text": "楼主补充", "is_link_owner": 1, "user": {"username": "作者"}}]}
                    ]
                },
            },
        ]
        fake_client.get_sub_comments.return_value = {
            "status": "ok",
            "result": {
                "comments": [
                    {"commentid": "s1", "text": "楼中楼1", "user": {"username": "乙"}},
                    {"commentid": "s2", "text": "楼中楼2", "user": {"username": "丙"}},
                ]
            },
        }
        thread = formatters.build_thread_payload(fake_client, 55, comment_limit=10)
        self.assertEqual(thread["post"]["body"], "完整HTML正文")
        self.assertEqual(thread["post"]["imgs"], ["https://img.example.com/full.jpg"])
        self.assertEqual(len(thread["owner_comments"]), 1)
        self.assertEqual([s["comment_id"] for s in thread["comments"][0]["sub_comments"]], ["s1", "s2"])
        md = formatters.render_thread_md(thread)
        self.assertIn("# 测试主帖", md)
        self.assertIn("完整HTML正文", md)
        self.assertIn("## 楼主回复", md)
        self.assertIn("楼中楼2", md)


if __name__ == "__main__":
    unittest.main()
