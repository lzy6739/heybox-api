"""Read-only HTTP client for XiaoHeiHe (Heybox) web API."""

from __future__ import annotations

import json
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .auth import sign_params
from .session import extract_session_meta, is_valid_cookie_value, parse_cookie

API_BASE = "https://api.xiaoheihe.cn"

_GAME_DETAIL_PATHS: dict[str, str] = {
    "pc": "/game/get_game_detail/",
    "console": "/game/console/get_game_detail/",
    "mobile": "/game/mobile/get_game_detail/",
}
_ALLOWED_IMAGE_EXTS = frozenset({"jpg", "jpeg", "png", "webp", "gif", "avif"})
_CONTENT_TYPE_EXT: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/avif": "avif",
}
MAX_IMAGE_BYTES = 20 * 1024 * 1024

DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Origin": "https://www.xiaoheihe.cn",
    "Referer": "https://www.xiaoheihe.cn/",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

EXIT_AUTH_REQUIRED = 2
EXIT_CAPTCHA = 3
EXIT_API_ERROR = 4
EXIT_NETWORK_ERROR = 5


class HeyboxAPIError(RuntimeError):
    """Structured error raised by HeyboxClient."""

    def __init__(
        self,
        kind: str,
        exit_code: int,
        message: str,
        *,
        status: str | None = None,
        raw: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.exit_code = exit_code
        self.status = status
        self.message = message
        self.raw = raw

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "kind": self.kind,
            "exit_code": self.exit_code,
            "message": self.message,
        }
        if self.status is not None:
            payload["status"] = self.status
        return payload


class HeyboxClient:
    """Read-only GET client with offline hkey signing and direct-by-default networking."""

    def __init__(
        self,
        *,
        proxy: str | None = None,
        min_interval: float = 0.5,
        timeout: float = 15.0,
        cookie: str | None = None,
        heybox_id: str | None = None,
    ) -> None:
        self.proxy = proxy
        self.min_interval = max(0.0, float(min_interval))
        self.timeout = float(timeout)
        self.cookie = cookie
        if heybox_id is not None:
            self.heybox_id = str(heybox_id).strip()
        elif cookie:
            _, extracted_id, _ = extract_session_meta(cookie)
            self.heybox_id = extracted_id
        else:
            self.heybox_id = ""
        self._last_request_at = 0.0

        proxy_map = {} if not proxy else {"http": proxy, "https": proxy}
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxy_map))

    def _throttle(self) -> None:
        if self.min_interval <= 0:
            return
        elapsed = time.monotonic() - self._last_request_at
        if self._last_request_at > 0 and elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last_request_at = time.monotonic()

    def get_text(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        rnd: str | None = None,
    ) -> str:
        """Send a signed read-only GET request and return decoded response text."""
        query = sign_params(path, rnd=rnd)
        if self.heybox_id and (not params or "heybox_id" not in params):
            query["heybox_id"] = self.heybox_id
        if params:
            for key, value in params.items():
                if value is not None:
                    query[key] = value

        url = f"{API_BASE}{path}?{urllib.parse.urlencode(query)}"
        headers = dict(DEFAULT_HEADERS)
        if self.cookie:
            headers["Cookie"] = self.cookie

        req = urllib.request.Request(url, headers=headers, method="GET")
        self._throttle()

        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise HeyboxAPIError(
                    "auth_required",
                    EXIT_AUTH_REQUIRED,
                    f"HTTP {exc.code}: authentication required for {path}",
                    status="http_401",
                ) from exc
            raise HeyboxAPIError(
                "api_error",
                EXIT_API_ERROR,
                f"HTTP {exc.code} calling {path}: {exc.reason}",
                status=f"http_{exc.code}",
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise HeyboxAPIError(
                "network_error",
                EXIT_NETWORK_ERROR,
                f"Network error calling {path}: {exc}",
            ) from exc

    def _raise_for_status(self, path: str, data: dict[str, Any]) -> None:
        status = data.get("status")
        if status == "ok":
            return
        msg = str(data.get("msg") or "")
        if status in ("login", "relogin"):
            raise HeyboxAPIError(
                "auth_required",
                EXIT_AUTH_REQUIRED,
                msg or f"Login required for {path}",
                status=status,
                raw=data,
            )
        if status == "show_captcha":
            raise HeyboxAPIError(
                "captcha",
                EXIT_CAPTCHA,
                msg or f"Captcha challenge returned by {path}",
                status=status,
                raw=data,
            )
        raise HeyboxAPIError(
            "api_error",
            EXIT_API_ERROR,
            msg or f"API error ({status}) calling {path}",
            status=str(status) if status is not None else None,
            raw=data,
        )

    def get_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        rnd: str | None = None,
    ) -> dict[str, Any]:
        """Send a signed read-only GET request and validate JSON response status."""
        raw_text = self.get_text(path, params, rnd=rnd)

        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise HeyboxAPIError(
                "network_error",
                EXIT_NETWORK_ERROR,
                f"Invalid JSON response from {path}: {exc}",
            ) from exc

        if not isinstance(data, dict):
            raise HeyboxAPIError(
                "api_error",
                EXIT_API_ERROR,
                f"Unexpected response type from {path}: {type(data).__name__}",
            )

        self._raise_for_status(path, data)
        return data

    # --- Stage 1 guest read-only endpoints ---

    def get_news(self, *, offset: int = 0, limit: int = 20) -> dict[str, Any]:
        return self.get_json("/bbs/app/feeds/news", {"offset": offset, "limit": limit})

    def get_feeds(self, *, offset: int = 0, limit: int = 20, pull: int = 1) -> dict[str, Any]:
        return self.get_json(
            "/bbs/app/feeds",
            {"offset": offset, "limit": limit, "pull": int(pull)},
        )

    def get_game_infos(self, appids: list[str | int]) -> dict[str, Any]:
        joined = ",".join(str(a).strip() for a in appids if str(a).strip())
        if not joined:
            raise ValueError("At least one appid is required")
        return self.get_json("/game/get_game_infos/", {"appids": joined})

    def get_game_detail(self, appid: str | int, *, platform: str = "auto") -> dict[str, Any]:
        """Fetch game detail; when platform='auto', fall back pc -> console -> mobile."""
        aid = str(appid).strip()
        if platform in _GAME_DETAIL_PATHS:
            return self.get_json(_GAME_DETAIL_PATHS[platform], {"appid": aid})
        if platform != "auto":
            raise ValueError(f"Unsupported platform: {platform!r}")

        last_err: HeyboxAPIError | None = None
        last_payload: dict[str, Any] | None = None
        for plat in ("pc", "console", "mobile"):
            try:
                data = self.get_json(_GAME_DETAIL_PATHS[plat], {"appid": aid})
            except HeyboxAPIError as exc:
                if exc.kind != "api_error":
                    raise
                last_err = exc
                continue
            res = data.get("result")
            if isinstance(res, dict) and (res.get("name") or res.get("name_en")):
                return data
            last_payload = data
        if last_payload is not None:
            return last_payload
        assert last_err is not None
        raise last_err

    # --- Stage 3: topic feeds, game reviews, user posts, and image download ---

    def get_topic_feeds(
        self,
        topic_id: str | int,
        *,
        offset: int = 0,
        limit: int = 20,
        sort_filter: str | None = None,
        lastval: str = "",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "topic_id": str(topic_id).strip(),
            "offset": offset,
            "limit": limit,
            "lastval": lastval,
            "dw": 604,
        }
        if sort_filter:
            params["sort_filter"] = sort_filter
        return self.get_json("/bbs/app/topic/feeds", params)

    def get_game_reviews(
        self,
        appid: str | int,
        *,
        offset: int = 0,
        limit: int = 20,
        sort: str = "hot",
    ) -> dict[str, Any]:
        return self.get_json(
            "/bbs/app/link/game/comments",
            {"appid": str(appid).strip(), "offset": offset, "limit": limit, "sort": sort},
        )

    def get_user_posts(
        self,
        userid: str | int,
        *,
        offset: int = 0,
        limit: int = 20,
    ) -> dict[str, Any]:
        return self.get_json(
            "/bbs/app/profile/user/link/list_v2",
            {"userid": str(userid).strip(), "offset": offset, "limit": limit},
        )

    def download_image(
        self,
        url: str,
        dest_dir: Path,
        *,
        index: int,
        overwrite: bool = False,
        max_bytes: int = MAX_IMAGE_BYTES,
    ) -> dict[str, Any]:
        """Download a single image directly with strict extension and size guards."""
        if not url.startswith(("http://", "https://")):
            raise HeyboxAPIError("api_error", EXIT_API_ERROR, f"不支持的图片 URL：{url}")

        req = urllib.request.Request(url, headers=dict(DEFAULT_HEADERS), method="GET")
        self._throttle()

        try:
            with self._opener.open(req, timeout=self.timeout) as resp:
                ctype_raw = str(resp.headers.get("Content-Type") or "")
                ctype = ctype_raw.split(";", 1)[0].strip().lower()
                raw_data = resp.read(max_bytes + 1)
        except urllib.error.HTTPError as exc:
            raise HeyboxAPIError(
                "api_error",
                EXIT_API_ERROR,
                f"HTTP {exc.code} downloading image: {exc.reason}",
                status=f"http_{exc.code}",
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise HeyboxAPIError(
                "network_error",
                EXIT_NETWORK_ERROR,
                f"Network error downloading image: {exc}",
            ) from exc

        if len(raw_data) > max_bytes:
            raise HeyboxAPIError(
                "api_error",
                EXIT_API_ERROR,
                f"图片超过上限 ({max_bytes} bytes)",
            )

        ext = _CONTENT_TYPE_EXT.get(ctype)
        if not ext:
            url_path = urllib.parse.urlparse(url).path
            suffix = Path(url_path).suffix.lstrip(".").lower()
            if suffix in _ALLOWED_IMAGE_EXTS:
                ext = "jpg" if suffix == "jpeg" else suffix
            elif ctype.startswith("image/"):
                ext = "jpg"
            else:
                raise HeyboxAPIError(
                    "api_error",
                    EXIT_API_ERROR,
                    f"拒绝非图片响应（Content-Type={ctype or 'unknown'}）",
                )

        target_dir = Path(dest_dir)
        dest_path = target_dir / f"pic_{index:02d}.{ext}"
        if dest_path.exists() and not overwrite:
            return {
                "index": index,
                "url": url,
                "path": str(dest_path),
                "bytes": dest_path.stat().st_size,
                "skipped": True,
            }

        target_dir.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(raw_data)
        return {
            "index": index,
            "url": url,
            "path": str(dest_path),
            "bytes": len(raw_data),
            "skipped": False,
        }

    # --- Stage 2 session-aware read-only endpoints ---

    def get_user_permission(self) -> dict[str, Any]:
        """Fetch user permissions (returns top-level JSON without a status wrapper on success)."""
        path = "/bbs/app/api/user/permission"
        raw_text = self.get_text(path)
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise HeyboxAPIError(
                "network_error",
                EXIT_NETWORK_ERROR,
                f"Invalid JSON response from {path}: {exc}",
            ) from exc
        if not isinstance(data, dict):
            raise HeyboxAPIError(
                "api_error",
                EXIT_API_ERROR,
                f"Unexpected response type from {path}: {type(data).__name__}",
            )
        if "status" in data and data.get("status") != "ok":
            self._raise_for_status(path, data)
        return data

    def get_link_web_view(self, link_id: str | int) -> str:
        """Fetch the full post HTML view (contains #post-content and data-original images)."""
        return self.get_text("/bbs/app/link/web/view", {"link_id": str(link_id).strip()})

    def get_user_profile(self, userid: str | int) -> dict[str, Any]:
        return self.get_json("/bbs/app/profile/user/profile", {"userid": str(userid).strip()})

    def search(
        self,
        query: str,
        *,
        search_type: str = "general",
        offset: int = 0,
        limit: int = 20,
        game_type: str | None = None,
        time_range: str | None = None,
        filter_tag: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "q": query,
            "search_type": search_type,
            "offset": offset,
            "limit": limit,
            "is_pull_down": 0,
            "dw": 628,
        }
        if search_type == "game" and game_type:
            params["game_type"] = game_type
        if search_type == "link" and time_range:
            params["time_range"] = time_range
        if filter_tag:
            params["filter_tag"] = filter_tag
        return self.get_json("/bbs/app/api/general/search/v1", params)

    def get_link_tree(
        self,
        link_id: str | int,
        *,
        page: int = 1,
        limit: int = 20,
        owner_only: bool = False,
        root_comment_id: str | int | None = None,
        comment_id: str | int | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "link_id": str(link_id).strip(),
            "is_first": 1 if page == 1 else 0,
            "page": page,
            "index": 1,
            "limit": limit,
            "owner_only": 1 if owner_only else 0,
        }
        if root_comment_id is not None and str(root_comment_id).strip():
            params["root_comment_id"] = str(root_comment_id).strip()
        if comment_id is not None and str(comment_id).strip():
            params["comment_id"] = str(comment_id).strip()
        return self.get_json("/bbs/app/link/tree", params)

    def get_sub_comments(
        self,
        root_comment_id: str | int,
        *,
        lastval: str = "",
    ) -> dict[str, Any]:
        return self.get_json(
            "/bbs/app/comment/sub/comments",
            {"root_comment_id": str(root_comment_id).strip(), "lastval": lastval},
        )

    def verify_session(self) -> dict[str, Any]:
        """Validate current session cookie without ever exposing raw credentials."""
        parsed = parse_cookie(self.cookie or "")
        _, meta_id, meta_nick = extract_session_meta(self.cookie or "")
        heybox_id = self.heybox_id or meta_id
        has_xhh_tokenid = is_valid_cookie_value(parsed.get("x_xhh_tokenid"))

        if not self.cookie:
            return {
                "valid": False,
                "heybox_id": "",
                "nickname": "",
                "has_xhh_tokenid": False,
                "error": "未配置登录会话",
            }

        try:
            self.get_user_permission()
        except HeyboxAPIError as exc:
            return {
                "valid": False,
                "heybox_id": heybox_id,
                "nickname": meta_nick,
                "has_xhh_tokenid": has_xhh_tokenid,
                "error": exc.message,
            }

        nickname = meta_nick
        if heybox_id:
            try:
                prof = self.get_user_profile(heybox_id)
                res = prof.get("result") or {}
                user_obj = res.get("account_detail") or res.get("user") or res
                if isinstance(user_obj, dict):
                    nickname = str(
                        user_obj.get("username") or user_obj.get("nickname") or nickname or ""
                    ).strip()
            except HeyboxAPIError:
                pass

        return {
            "valid": True,
            "heybox_id": heybox_id,
            "nickname": nickname,
            "has_xhh_tokenid": has_xhh_tokenid,
            "error": "",
        }
