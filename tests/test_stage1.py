"""Offline unit tests for heybox-api Stage 1."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import unittest
import urllib.error
from unittest import mock

from heybox_lib import auth, client as client_mod, config, formatters


class TestAuth(unittest.TestCase):
    def test_normalize_path(self) -> None:
        self.assertEqual(auth.normalize_path("/bbs/app/feeds/news"), "/bbs/app/feeds/news/")
        self.assertEqual(auth.normalize_path("bbs/app/feeds/news/"), "/bbs/app/feeds/news/")
        self.assertEqual(auth.normalize_path("///"), "/")

    def test_gen_hkey_exact(self) -> None:
        path = "/bbs/app/feeds/news"
        ts = 1700000000
        nonce = "0123456789ABCDEF0123456789ABCDEF"

        # Independent reference matching live web JS (Tr with t+1, MixColumns on first 4 of last 6 bytes)
        alphabet = "AB45STUVWZEFGJ6CH01D237IXYPQRKLMN89"
        t_part = "".join(alphabet[:-2][ord(c) % (len(alphabet) - 2)] for c in str(ts + 1))
        p_part = "".join(alphabet[ord(c) % len(alphabet)] for c in "/bbs/app/feeds/news/")
        n_part = "".join(alphabet[ord(c) % len(alphabet)] for c in nonce)
        interleaved = "".join(
            part[i]
            for i in range(max(len(t_part), len(p_part), len(n_part)))
            for part in (t_part, p_part, n_part)
            if i < len(part)
        )[:20]
        digest = hashlib.md5(interleaved.encode()).hexdigest()
        b = [ord(c) for c in digest[-6:]]
        mixed = auth._mix_bytes(b)
        # Ensure bytes 4 and 5 are preserved unchanged
        self.assertEqual(mixed[4:], b[4:])
        expected_suffix = f"{sum(mixed) % 100:02d}"
        expected_prefix = "".join(alphabet[:-4][ord(c) % (len(alphabet) - 4)] for c in digest[:5])

        hkey = auth.gen_hkey(path, ts, nonce)
        self.assertEqual(len(hkey), 7)
        self.assertEqual(hkey, expected_prefix + expected_suffix)

    def test_gen_rnd15(self) -> None:
        ts = 1700000000
        nonce = "A" * 32
        secret = b"Z7mFG4tQp9Ws2LxB8H"
        expected = hmac.new(secret, secret + f"{nonce}{ts}:{nonce}".encode(), hashlib.sha256).hexdigest()
        self.assertEqual(auth.gen_rnd15(ts, nonce), f"15:{expected}")

    def test_sign_params_defaults_and_rnd16(self) -> None:
        params = auth.sign_params("/game/get_game_detail/", ts=1700000000, nonce="B" * 32)
        self.assertEqual(params["x_os_type"], "Windows")
        self.assertEqual(params["version"], "999.0.4")
        self.assertEqual(params["_time"], 1700000000)
        self.assertEqual(params["nonce"], "B" * 32)
        self.assertEqual(len(params["hkey"]), 7)
        self.assertNotIn("_rnd", params)

        params15 = auth.sign_params("/game/get_game_detail/", ts=1700000000, nonce="B" * 32, rnd="15")
        self.assertTrue(params15["_rnd"].startswith("15:"))

        with self.assertRaises(NotImplementedError):
            auth.sign_params("/x", rnd="16")


class TestConfig(unittest.TestCase):
    def test_env_override_and_empty_proxy(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"HEYBOX_MIN_INTERVAL": "1.25", "HEYBOX_TIMEOUT": "30", "HEYBOX_PROXY": ""},
            clear=False,
        ):
            cfg = config.load_config()
        self.assertEqual(cfg["min_interval"], 1.25)
        self.assertEqual(cfg["timeout"], 30.0)
        self.assertIsNone(cfg["proxy"])


class TestClient(unittest.TestCase):
    def test_direct_proxy_ignores_env(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"http_proxy": "http://127.0.0.1:8080", "https_proxy": "http://127.0.0.1:8080"},
            clear=False,
        ):
            cli_direct = client_mod.HeyboxClient(proxy=None, min_interval=0)
            cli_proxy = client_mod.HeyboxClient(proxy="http://127.0.0.1:8888", min_interval=0)

        direct_handlers = [
            h for h in cli_direct._opener.handlers if isinstance(h, client_mod.urllib.request.ProxyHandler)
        ]
        self.assertEqual(len(direct_handlers), 0)

        proxy_handlers = [
            h for h in cli_proxy._opener.handlers if isinstance(h, client_mod.urllib.request.ProxyHandler)
        ]
        self.assertEqual(len(proxy_handlers), 1)
        self.assertEqual(
            proxy_handlers[0].proxies,
            {"http": "http://127.0.0.1:8888", "https": "http://127.0.0.1:8888"},
        )

    def _mock_response(self, payload: dict) -> mock.MagicMock:
        raw = json.dumps(payload).encode("utf-8")
        resp = mock.MagicMock()
        resp.read.return_value = raw
        resp.__enter__.return_value = resp
        resp.__exit__.return_value = False
        return resp

    def test_error_classification(self) -> None:
        cli = client_mod.HeyboxClient(min_interval=0)

        cases = [
            ({"status": "login", "msg": "请登录"}, "auth_required", 2),
            ({"status": "relogin", "msg": "重新登录"}, "auth_required", 2),
            ({"status": "show_captcha", "msg": ""}, "captcha", 3),
            ({"status": "failed", "msg": "bad param"}, "api_error", 4),
        ]
        for payload, kind, code in cases:
            with mock.patch.object(cli._opener, "open", return_value=self._mock_response(payload)):
                with self.assertRaises(client_mod.HeyboxAPIError) as ctx:
                    cli.get_news()
            self.assertEqual(ctx.exception.kind, kind)
            self.assertEqual(ctx.exception.exit_code, code)

        with mock.patch.object(
            cli._opener,
            "open",
            side_effect=urllib.error.URLError("unreachable"),
        ):
            with self.assertRaises(client_mod.HeyboxAPIError) as ctx:
                cli.get_news()
        self.assertEqual(ctx.exception.kind, "network_error")
        self.assertEqual(ctx.exception.exit_code, 5)


class TestFormatters(unittest.TestCase):
    def test_banner_filtered_and_days_cutoff(self) -> None:
        now = 1_800_000_000
        raw_result = {
            "links": [
                {"content_type": 23, "banners": [{}]},
                {"linkid": 100, "title": "recent", "create_at": now - 86400, "topics": [{"topic_id": 1, "name": "Steam"}]},
                {"linkid": 200, "title": "old", "create_at": now - 10 * 86400},
            ]
        }
        items = formatters.normalize_feed_list(raw_result, days=3, now=now)
        self.assertEqual([i["link_id"] for i in items], ["100"])
        self.assertEqual(items[0]["url"], "https://www.xiaoheihe.cn/app/bbs/link/100")

    def test_game_detail_normalization(self) -> None:
        raw = {
            "appid": 2358720,
            "steam_appid": 2358720,
            "name": "黑神话：悟空",
            "name_en": "Black Myth: Wukong",
            "score": "9.8",
            "is_free": False,
            "price": {
                "current": "187.6",
                "initial": "268",
                "discount": 30,
                "is_lowest": 1,
                "new_lowest": 0,
                "lowest_price": "187.6",
                "lowest_discount": 30,
                "deadline_date": "剩余9天",
            },
            "heybox_price": {
                "cost_coin": 187600,
                "original_coin": 268000,
                "discount": 30,
                "is_lowest": 1,
                "coupon_info": {"coupon_desc": "领券立减10", "final_price": "178"},
            },
            "menu_v2": [{"title": "发布时间：", "value": "2024年08月20日"}],
            "common_tags": [{"name": "动作"}, {"name": "神话"}],
            "topic_detail": {"topic_id": 12345},
            "about_the_game": "<p>西游<b>题材</b>动作RPG</p>",
        }
        detail = formatters.normalize_game_detail(raw)
        self.assertEqual(detail["heybox_price"]["current_yuan"], 187.6)
        self.assertEqual(detail["heybox_price"]["original_yuan"], 268.0)
        self.assertEqual(detail["heybox_price"]["coupon_desc"], "领券立减10")
        self.assertEqual(detail["heybox_price"]["final_price"], "178")
        self.assertEqual(detail["meta"]["发布时间"], "2024年08月20日")
        self.assertEqual(detail["tags"], ["动作", "神话"])
        self.assertEqual(detail["topic_id"], 12345)
        self.assertEqual(detail["about"], "西游题材动作RPG")


if __name__ == "__main__":
    unittest.main()
