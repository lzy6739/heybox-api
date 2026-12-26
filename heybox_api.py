#!/usr/bin/env python3
"""Read-only XiaoHeiHe (Heybox) API CLI."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from heybox_lib.browser_login import capture_cookie_via_browser
from heybox_lib.client import HeyboxAPIError, HeyboxClient
from heybox_lib.config import load_config
from heybox_lib.formatters import (
    build_thread_payload,
    normalize_comment_groups,
    normalize_feed_list,
    normalize_game_detail,
    normalize_game_info,
    normalize_game_reviews,
    normalize_link_detail,
    normalize_search_result,
    normalize_sub_comments,
    render_comments,
    render_feed_list,
    render_game_detail,
    render_game_infos,
    render_game_reviews,
    render_link_detail,
    render_search_result,
    render_sub_comments,
    render_thread_md,
)
from heybox_lib.session import clear_session, load_session, save_session


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _build_client(
    args: argparse.Namespace,
    cfg: dict[str, Any],
    *,
    cookie_override: str | None = None,
    use_session: bool = True,
) -> HeyboxClient:
    proxy = args.proxy if args.proxy is not None else cfg.get("proxy")
    timeout = args.timeout if args.timeout is not None else cfg.get("timeout", 15.0)
    min_interval = (
        args.min_interval if args.min_interval is not None else cfg.get("min_interval", 0.5)
    )
    cookie = cookie_override
    heybox_id = None
    if cookie is None and use_session:
        sess = load_session(cfg["session_file"])
        if sess:
            cookie = sess["cookie"]
            heybox_id = sess.get("heybox_id") or None
    return HeyboxClient(
        proxy=proxy or None,
        timeout=timeout,
        min_interval=min_interval,
        cookie=cookie,
        heybox_id=heybox_id,
    )


def _add_output_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Output normalized JSON")
    parser.add_argument("--raw", action="store_true", help="Output raw API JSON")


# --- Stage 1 commands ---


def _cmd_news(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_news(offset=args.offset, limit=args.limit)
    if args.raw:
        _print_json(data)
        return 0
    items = normalize_feed_list(data.get("result") or {}, days=args.days, limit=args.limit)
    if args.json:
        _print_json({"items": items})
    else:
        print(render_feed_list(items, heading=f"小黑盒资讯（{len(items)} 条）"))
    return 0


def _cmd_feeds(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_feeds(offset=args.offset, limit=args.limit, pull=args.pull)
    if args.raw:
        _print_json(data)
        return 0
    items = normalize_feed_list(data.get("result") or {}, days=args.days, limit=args.limit)
    if args.json:
        _print_json({"items": items})
    else:
        print(render_feed_list(items, heading=f"小黑盒动态（{len(items)} 条）"))
    return 0


def _cmd_game(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_game_detail(args.appid, platform=args.platform)
    if args.raw:
        _print_json(data)
        return 0
    detail = normalize_game_detail(data.get("result") or {})
    if args.json:
        _print_json(detail)
    else:
        print(render_game_detail(detail))
    return 0


def _cmd_games(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_game_infos(args.appids)
    if args.raw:
        _print_json(data)
        return 0
    base_infos = (data.get("result") or {}).get("base_infos") or []
    items = [normalize_game_info(entry) for entry in base_infos if isinstance(entry, dict)]
    if args.json:
        _print_json({"items": items})
    else:
        print(render_game_infos(items))
    return 0


# --- Stage 2 session commands ---


def _cmd_login(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    session_file = cfg["session_file"]
    cookie = ""
    if args.browser:
        if not args.json:
            print("正在打开独立临时浏览器（直连），请在窗口内完成小黑盒登录...", file=sys.stderr)
        try:
            cookie = capture_cookie_via_browser(
                chrome_path=args.chrome,
                timeout=args.timeout_login,
            )
        except RuntimeError as exc:
            if args.json:
                _print_json({"error": {"kind": "login_failed", "message": str(exc)}})
            else:
                print(f"登录失败：{exc}", file=sys.stderr)
            return 1
    elif args.cookie_file:
        path = Path(args.cookie_file)
        if not path.exists():
            msg = f"Cookie 文件不存在：{path}"
            if args.json:
                _print_json({"error": {"kind": "login_failed", "message": msg}})
            else:
                print(f"登录失败：{msg}", file=sys.stderr)
            return 1
        cookie = path.read_text(encoding="utf-8").strip()
    elif args.cookie_stdin:
        cookie = sys.stdin.read().strip()

    try:
        saved = save_session(session_file, cookie)
    except ValueError as exc:
        if args.json:
            _print_json({"error": {"kind": "login_failed", "message": str(exc)}})
        else:
            print(f"登录失败：{exc}", file=sys.stderr)
        return 1

    client = _build_client(args, cfg, cookie_override=saved["cookie"], use_session=False)
    status = client.verify_session()
    if status.get("valid") and (status.get("nickname") or status.get("heybox_id")):
        saved = save_session(
            session_file,
            saved["cookie"],
            heybox_id=status.get("heybox_id") or saved["heybox_id"],
            nickname=status.get("nickname") or saved["nickname"],
        )

    out = {
        "saved": True,
        "valid": bool(status.get("valid")),
        "heybox_id": saved.get("heybox_id", ""),
        "nickname": saved.get("nickname", ""),
        "has_xhh_tokenid": bool(status.get("has_xhh_tokenid")),
        "session_file": session_file,
    }
    if status.get("error"):
        out["warning"] = status["error"]

    if args.json:
        _print_json(out)
    else:
        who = out["nickname"] or f"heybox_id={out['heybox_id'] or '未知'}"
        state = "已验证有效" if out["valid"] else f"已保存但校验未通过（{out.get('warning', '')}）"
        print(f"会话{state}：{who} -> {session_file} (0600)")
        if not out["has_xhh_tokenid"]:
            print("提示：未检测到 x_xhh_tokenid，如部分接口触发风控请重新执行 login --browser。", file=sys.stderr)
    return 0 if out["valid"] else 2


def _cmd_login_status(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    session_file = cfg["session_file"]
    sess = load_session(session_file)
    if not sess:
        out = {
            "logged_in": False,
            "valid": False,
            "heybox_id": "",
            "nickname": "",
            "has_xhh_tokenid": False,
            "session_file": session_file,
        }
        if args.json:
            _print_json(out)
        else:
            print(f"未登录（未找到有效会话文件：{session_file}）")
        return 0

    client = _build_client(args, cfg, cookie_override=sess["cookie"], use_session=False)
    status = client.verify_session()
    out = {
        "logged_in": True,
        "valid": bool(status.get("valid")),
        "heybox_id": status.get("heybox_id") or sess.get("heybox_id", ""),
        "nickname": status.get("nickname") or sess.get("nickname", ""),
        "has_xhh_tokenid": bool(status.get("has_xhh_tokenid")),
        "session_file": session_file,
    }
    if status.get("error"):
        out["error"] = status["error"]

    if args.json:
        _print_json(out)
    else:
        who = out["nickname"] or f"heybox_id={out['heybox_id'] or '未知'}"
        if out["valid"]:
            print(f"登录态有效：{who} (x_xhh_tokenid={'有' if out['has_xhh_tokenid'] else '无'})")
        else:
            print(f"登录态无效：{who} | {out.get('error', '')}")
    return 0


def _cmd_logout(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    removed = clear_session(cfg["session_file"])
    out = {"removed": removed, "session_file": cfg["session_file"]}
    if args.json:
        _print_json(out)
    else:
        print("已清理本地会话文件。" if removed else "本地无会话文件。")
    return 0


# --- Stage 2 read-only commands ---


def _cmd_search(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.search(
        args.query,
        search_type=args.type,
        offset=args.offset,
        limit=args.limit,
        game_type=args.game_type,
        time_range=args.time_range,
        filter_tag=args.filter_tag,
    )
    if args.raw:
        _print_json(data)
        return 0
    parsed = normalize_search_result(
        data.get("result") or {},
        search_type=args.type,
        days=args.days,
        limit=args.limit,
    )
    if args.json:
        _print_json(parsed)
    else:
        print(render_search_result(parsed, query=args.query))
    return 0


def _cmd_detail(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_link_tree(args.link_id, page=1, limit=1, owner_only=False)
    if args.raw:
        _print_json(data)
        return 0
    web_html: str | None = None
    try:
        web_html = client.get_link_web_view(args.link_id)
    except HeyboxAPIError:
        web_html = None
    detail = normalize_link_detail(data.get("result") or {}, web_html=web_html)
    if args.json:
        _print_json(detail)
    else:
        print(render_link_detail(detail))
    return 0


def _cmd_comments(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_link_tree(
        args.link_id,
        page=args.page,
        limit=args.limit,
        owner_only=args.owner_only,
    )
    if args.raw:
        _print_json(data)
        return 0
    items = normalize_comment_groups(data.get("result") or {}, limit=args.limit)
    if args.json:
        _print_json({"link_id": str(args.link_id), "owner_only": args.owner_only, "comments": items})
    else:
        tag = "楼主回复" if args.owner_only else f"第 {args.page} 页评论"
        print(render_comments(items, heading=f"帖子 {args.link_id} {tag}（{len(items)} 条）"))
    return 0


def _cmd_subcomments(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_sub_comments(args.root_comment_id, lastval=args.lastval)
    if args.raw:
        _print_json(data)
        return 0
    items = normalize_sub_comments(data.get("result") or {}, limit=args.limit)
    if args.json:
        _print_json({"root_comment_id": str(args.root_comment_id), "comments": items})
    else:
        print(render_sub_comments(items, root_comment_id=str(args.root_comment_id)))
    return 0


def _cmd_thread(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    payload = build_thread_payload(
        client,
        args.link_id,
        comment_limit=args.comment_limit,
        include_owner_only=not args.no_owner_only,
        expand_sub=not args.no_sub,
    )
    if args.format == "json":
        _print_json(payload)
    else:
        print(render_thread_md(payload))
    return 0


# --- Stage 3 commands ---


def _cmd_topic(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    topic_id = args.topic_id
    if args.appid:
        gdata = client.get_game_detail(args.appid, platform=args.platform)
        topic_detail = (gdata.get("result") or {}).get("topic_detail")
        resolved = topic_detail.get("topic_id") if isinstance(topic_detail, dict) else None
        if not resolved:
            msg = f"未从游戏 appid={args.appid} 解析到 topic_id"
            if args.json or args.raw:
                _print_json({"error": {"kind": "api_error", "message": msg}})
            else:
                print(f"错误：{msg}", file=sys.stderr)
            return 4
        topic_id = str(resolved)
    if not topic_id:
        msg = "必须提供 topic_id 或 --appid"
        if args.json or args.raw:
            _print_json({"error": {"kind": "usage_error", "message": msg}})
        else:
            print(f"错误：{msg}", file=sys.stderr)
        return 1

    data = client.get_topic_feeds(
        topic_id,
        offset=args.offset,
        limit=args.limit,
        sort_filter=args.sort,
    )
    if args.raw:
        _print_json(data)
        return 0
    items = normalize_feed_list(data.get("result") or {}, days=args.days, limit=args.limit)
    if args.json:
        _print_json({"topic_id": str(topic_id), "items": items})
    else:
        print(render_feed_list(items, heading=f"话题 {topic_id} 帖子（{len(items)} 条）"))
    return 0


def _cmd_reviews(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_game_reviews(
        args.appid,
        offset=args.offset,
        limit=args.limit,
        sort=args.sort,
    )
    if args.raw:
        _print_json(data)
        return 0
    items = normalize_game_reviews(data.get("result") or {}, days=args.days, limit=args.limit)
    if args.json:
        _print_json({"appid": str(args.appid), "items": items})
    else:
        print(render_game_reviews(items, appid=str(args.appid)))
    return 0


def _cmd_user_posts(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_user_posts(args.userid, offset=args.offset, limit=args.limit)
    if args.raw:
        _print_json(data)
        return 0
    items = normalize_feed_list(data.get("result") or {}, days=args.days, limit=args.limit)
    if args.json:
        _print_json({"userid": str(args.userid), "items": items})
    else:
        print(render_feed_list(items, heading=f"用户 {args.userid} 发帖（{len(items)} 条）"))
    return 0


def _cmd_fetch_pics(args: argparse.Namespace, cfg: dict[str, Any]) -> int:
    client = _build_client(args, cfg)
    data = client.get_link_tree(args.link_id, page=1, limit=1, owner_only=False)
    web_html: str | None = None
    try:
        web_html = client.get_link_web_view(args.link_id)
    except HeyboxAPIError:
        web_html = None
    detail = normalize_link_detail(data.get("result") or {}, web_html=web_html)
    urls = (detail.get("imgs") or [])[: max(0, args.limit)]

    dest_dir = Path(args.out)
    downloaded: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for idx, url in enumerate(urls, 1):
        try:
            downloaded.append(
                client.download_image(url, dest_dir, index=idx, overwrite=args.overwrite)
            )
        except HeyboxAPIError as exc:
            errors.append({"url": url, "error": exc.message})

    out = {
        "link_id": str(args.link_id),
        "out_dir": str(dest_dir),
        "total_found": len(detail.get("imgs") or []),
        "attempted": len(urls),
        "downloaded": downloaded,
        "errors": errors,
    }
    if args.json:
        _print_json(out)
    else:
        saved = [d for d in downloaded if not d.get("skipped")]
        skipped = [d for d in downloaded if d.get("skipped")]
        print(
            f"帖子 {args.link_id} 图片：共找到 {out['total_found']} 张，"
            f"保存 {len(saved)} 张，跳过 {len(skipped)} 张，失败 {len(errors)} 张 -> {dest_dir}"
        )
        for item in downloaded:
            tag = "跳过" if item.get("skipped") else "已保存"
            print(f"- [{tag}] {item['path']} ({item['bytes']} bytes)")
        for err in errors:
            print(f"- [失败] {err['url']} | {err['error']}", file=sys.stderr)
    return 0 if not errors or downloaded else 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="heybox_api.py",
        description="Read-only XiaoHeiHe (Heybox) API CLI with offline hkey signing.",
    )
    parser.add_argument("--proxy", default=None, help="Explicit HTTP proxy URL (default: direct)")
    parser.add_argument("--timeout", type=float, default=None, help="Request timeout in seconds")
    parser.add_argument(
        "--min-interval",
        type=float,
        default=None,
        help="Minimum interval between requests in seconds",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    # Stage 1
    p_news = sub.add_parser("news", help="Fetch XiaoHeiHe news feed (guest)")
    p_news.add_argument("--offset", type=int, default=0)
    p_news.add_argument("--limit", type=int, default=20)
    p_news.add_argument("--days", type=int, default=None, help="Only keep items within last N days")
    _add_output_flags(p_news)
    p_news.set_defaults(func=_cmd_news)

    p_feeds = sub.add_parser("feeds", help="Fetch XiaoHeiHe community feeds (guest)")
    p_feeds.add_argument("--offset", type=int, default=0)
    p_feeds.add_argument("--limit", type=int, default=20)
    p_feeds.add_argument("--pull", type=int, choices=[0, 1], default=1)
    p_feeds.add_argument("--days", type=int, default=None, help="Only keep items within last N days")
    _add_output_flags(p_feeds)
    p_feeds.set_defaults(func=_cmd_feeds)

    p_game = sub.add_parser("game", help="Fetch game detail, score and prices (guest)")
    p_game.add_argument("appid", help="Steam/Heybox appid, e.g. 2358720 or 900000091")
    p_game.add_argument(
        "--platform",
        choices=["auto", "pc", "console", "mobile"],
        default="auto",
        help="Game platform endpoint (default: auto fallback pc -> console -> mobile)",
    )
    _add_output_flags(p_game)
    p_game.set_defaults(func=_cmd_game)

    p_games = sub.add_parser("games", help="Batch fetch basic game infos and prices (guest)")
    p_games.add_argument("appids", nargs="+", help="One or more Steam/Heybox appids")
    _add_output_flags(p_games)
    p_games.set_defaults(func=_cmd_games)

    # Stage 2: session
    p_login = sub.add_parser("login", help="Save read-only login session (mode 0600)")
    mode = p_login.add_mutually_exclusive_group(required=True)
    mode.add_argument("--browser", action="store_true", help="Open isolated temp Chrome for login")
    mode.add_argument("--cookie-file", help="Import Cookie header string from a file")
    mode.add_argument("--cookie-stdin", action="store_true", help="Import Cookie header from stdin")
    p_login.add_argument("--chrome", default=None, help="Explicit Chrome/Chromium executable path")
    p_login.add_argument(
        "--login-timeout",
        dest="timeout_login",
        type=int,
        default=180,
        help="Browser login wait timeout in seconds",
    )
    p_login.add_argument("--json", action="store_true", help="Output JSON")
    p_login.set_defaults(func=_cmd_login)

    p_status = sub.add_parser("login-status", help="Check current read-only session status")
    p_status.add_argument("--json", action="store_true", help="Output JSON")
    p_status.set_defaults(func=_cmd_login_status)

    p_logout = sub.add_parser("logout", help="Delete local session file")
    p_logout.add_argument("--json", action="store_true", help="Output JSON")
    p_logout.set_defaults(func=_cmd_logout)

    # Stage 2: search & thread reading
    p_search = sub.add_parser("search", help="Search XiaoHeiHe (requires login)")
    p_search.add_argument("query", help="Search keyword")
    p_search.add_argument(
        "--type",
        choices=["general", "link", "game", "user"],
        default="general",
        help="Search category",
    )
    p_search.add_argument("--game-type", default=None, help="Optional game_type filter")
    p_search.add_argument("--time-range", default=None, help="Optional time_range filter (link)")
    p_search.add_argument("--filter-tag", default=None, help="Optional filter_tag")
    p_search.add_argument("--offset", type=int, default=0)
    p_search.add_argument("--limit", type=int, default=20)
    p_search.add_argument("--days", type=int, default=None, help="Filter link items to last N days")
    _add_output_flags(p_search)
    p_search.set_defaults(func=_cmd_search)

    p_detail = sub.add_parser("detail", help="Fetch full post body, links and images")
    p_detail.add_argument("link_id", help="Post link_id")
    _add_output_flags(p_detail)
    p_detail.set_defaults(func=_cmd_detail)

    p_comments = sub.add_parser("comments", help="Fetch post comments via /bbs/app/link/tree")
    p_comments.add_argument("link_id", help="Post link_id")
    p_comments.add_argument("--page", type=int, default=1)
    p_comments.add_argument("--limit", type=int, default=20)
    p_comments.add_argument("--owner-only", action="store_true", help="Only fetch author replies")
    _add_output_flags(p_comments)
    p_comments.set_defaults(func=_cmd_comments)

    p_sub = sub.add_parser("subcomments", help="Fetch nested sub-comments for a root comment")
    p_sub.add_argument("root_comment_id", help="Root comment ID")
    p_sub.add_argument("--lastval", default="", help="Pagination cursor (last sub-comment ID)")
    p_sub.add_argument("--limit", type=int, default=None)
    _add_output_flags(p_sub)
    p_sub.set_defaults(func=_cmd_subcomments)

    p_thread = sub.add_parser("thread", help="Aggregate post body, author replies and comments")
    p_thread.add_argument("link_id", help="Post link_id")
    p_thread.add_argument("--format", choices=["md", "json"], default="md")
    p_thread.add_argument("--comment-limit", type=int, default=20)
    p_thread.add_argument("--no-owner-only", action="store_true")
    p_thread.add_argument("--no-sub", action="store_true")
    p_thread.set_defaults(func=_cmd_thread)

    # Stage 3
    p_topic = sub.add_parser("topic", help="Fetch posts in a topic or game community")
    p_topic.add_argument("topic_id", nargs="?", default=None, help="Topic ID (optional if --appid set)")
    p_topic.add_argument("--appid", default=None, help="Resolve topic_id from game appid")
    p_topic.add_argument(
        "--platform",
        choices=["auto", "pc", "console", "mobile"],
        default="auto",
        help="Platform hint when resolving --appid",
    )
    p_topic.add_argument("--sort", default="hot", help="Sort filter, e.g. hot / new")
    p_topic.add_argument("--offset", type=int, default=0)
    p_topic.add_argument("--limit", type=int, default=20)
    p_topic.add_argument("--days", type=int, default=None, help="Only keep items within last N days")
    _add_output_flags(p_topic)
    p_topic.set_defaults(func=_cmd_topic)

    p_reviews = sub.add_parser("reviews", help="Fetch player game reviews for an appid")
    p_reviews.add_argument("appid", help="Steam/Heybox appid")
    p_reviews.add_argument("--sort", default="hot", help="Sort mode, e.g. hot / new")
    p_reviews.add_argument("--offset", type=int, default=0)
    p_reviews.add_argument("--limit", type=int, default=20)
    p_reviews.add_argument("--days", type=int, default=None, help="Only keep items within last N days")
    _add_output_flags(p_reviews)
    p_reviews.set_defaults(func=_cmd_reviews)

    p_uposts = sub.add_parser("user-posts", help="Fetch posts authored by a user")
    p_uposts.add_argument("userid", help="User ID")
    p_uposts.add_argument("--offset", type=int, default=0)
    p_uposts.add_argument("--limit", type=int, default=20)
    p_uposts.add_argument("--days", type=int, default=None, help="Only keep items within last N days")
    _add_output_flags(p_uposts)
    p_uposts.set_defaults(func=_cmd_user_posts)

    p_pics = sub.add_parser("fetch-pics", help="Download post body images on demand")
    p_pics.add_argument("link_id", help="Post link_id")
    p_pics.add_argument("--out", required=True, help="Output directory")
    p_pics.add_argument("--limit", type=int, default=10, help="Max images to download")
    p_pics.add_argument("--overwrite", action="store_true", help="Overwrite existing files")
    p_pics.add_argument("--json", action="store_true", help="Output JSON")
    p_pics.set_defaults(func=_cmd_fetch_pics)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config()

    try:
        return int(args.func(args, cfg))
    except HeyboxAPIError as exc:
        wants_json = (
            getattr(args, "json", False)
            or getattr(args, "raw", False)
            or getattr(args, "format", None) == "json"
        )
        if wants_json:
            _print_json({"error": exc.to_dict()})
        else:
            print(f"错误 [{exc.kind}]: {exc.message}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
