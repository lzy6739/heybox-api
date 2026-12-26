"""Normalization and text/Markdown rendering helpers for heybox-api."""

from __future__ import annotations

import html
from html.parser import HTMLParser
import json
import re
import time
from datetime import datetime
from typing import Any

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_BR_RE = re.compile(r"<(?:br|/p|/div|/li|/h[1-6])\s*/?>", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s<>\"'\]\)]+")
_SEARCH_UI_TYPES = frozenset({"filter_tag", "banners", "space", "header", "relevant_search"})
_BLOCK_TAGS = frozenset({"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "hr"})


class _PostContentParser(HTMLParser):
    """Extract text, image URLs, and links strictly inside #post-content (or <article>)."""

    def __init__(self, target_mode: str = "id") -> None:
        super().__init__(convert_charrefs=True)
        self.target_mode = target_mode
        self._active = False
        self._depth = 0
        self._skip_depth = 0
        self._found = False
        self.parts: list[str] = []
        self.imgs: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if not self._active:
            if self.target_mode == "id" and t == "div" and attr_map.get("id") == "post-content":
                self._active = True
                self._found = True
                self._depth = 1
            elif self.target_mode == "article" and t == "article":
                self._active = True
                self._found = True
                self._depth = 1
            return

        if t == "div" and self.target_mode == "id":
            self._depth += 1
        elif t == "article" and self.target_mode == "article":
            self._depth += 1

        if t in ("script", "style"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return

        if t in _BLOCK_TAGS:
            self.parts.append("\n")
        elif t == "img":
            src = (attr_map.get("data-original") or attr_map.get("src") or "").strip()
            if src and not src.startswith("data:"):
                self.imgs.append(src)
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href.startswith(("http://", "https://")):
                self.links.append(href)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if not self._active:
            return
        if t in ("script", "style") and self._skip_depth:
            self._skip_depth -= 1
            return
        if (self.target_mode == "id" and t == "div") or (
            self.target_mode == "article" and t == "article"
        ):
            self._depth -= 1
            if self._depth <= 0:
                self._active = False
                return
        if t in _BLOCK_TAGS and not self._skip_depth:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._active and not self._skip_depth:
            self.parts.append(data)


def parse_web_view_html(html_text: str | None) -> tuple[str, list[str], list[str]]:
    """Parse /bbs/app/link/web/view HTML into (body_text, imgs, external_links)."""
    if not html_text:
        return "", [], []
    parser = _PostContentParser(target_mode="id")
    parser.feed(html_text)
    if not parser._found:
        parser = _PostContentParser(target_mode="article")
        parser.feed(html_text)

    raw_body = "".join(parser.parts)
    lines = [_WS_RE.sub(" ", line).strip() for line in raw_body.splitlines()]
    body = "\n".join(line for line in lines if line)
    imgs = _dedup(parser.imgs)
    links = _dedup(parser.links + extract_urls(body))
    return body, imgs, links


def _parse_int_ts(val: Any) -> int | None:
    """Safely parse int, float, or numeric string Unix timestamp."""
    if val is None or val == "":
        return None
    try:
        parsed = int(float(val))
        return parsed if parsed > 0 else None
    except (TypeError, ValueError):
        return None


def format_timestamp(ts: int | float | str | None) -> str:
    """Format a Unix timestamp as local YYYY-MM-DD HH:MM."""
    val = _parse_int_ts(ts)
    if val is None:
        return ""
    try:
        return datetime.fromtimestamp(val).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OSError):
        return ""


def strip_html(text: str | None) -> str:
    """Convert an HTML fragment into compact plain text."""
    if not text:
        return ""
    cleaned = _BR_RE.sub("\n", str(text))
    cleaned = _TAG_RE.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    lines = [_WS_RE.sub(" ", line).strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line)


def _dedup(seq: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in seq:
        val = str(item or "").strip()
        if val and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def extract_urls(text: str | None) -> list[str]:
    """Extract deduplicated http(s) URLs from text."""
    if not text:
        return []
    return _dedup(_URL_RE.findall(str(text)))


def _coin_to_yuan(coin: Any) -> float | None:
    if coin is None or coin == "":
        return None
    try:
        return round(float(coin) / 1000.0, 2)
    except (TypeError, ValueError):
        return None


def _normalize_heybox_price(raw_price: Any) -> dict[str, Any] | None:
    if not isinstance(raw_price, dict) or not raw_price:
        return None
    coupon = raw_price.get("coupon_info") if isinstance(raw_price.get("coupon_info"), dict) else {}
    return {
        "current_yuan": _coin_to_yuan(raw_price.get("cost_coin")),
        "original_yuan": _coin_to_yuan(raw_price.get("original_coin")),
        "discount": raw_price.get("discount"),
        "is_lowest": bool(raw_price.get("is_lowest")),
        "new_lowest": bool(raw_price.get("new_lowest")),
        "coupon_desc": coupon.get("coupon_desc") or "",
        "final_price": coupon.get("final_price") or "",
    }


def _normalize_topics(raw_topics: Any) -> list[dict[str, Any]]:
    topics_out: list[dict[str, Any]] = []
    for topic in raw_topics or []:
        if isinstance(topic, dict) and topic.get("name"):
            topics_out.append(
                {
                    "topic_id": topic.get("topic_id"),
                    "name": str(topic["name"]),
                }
            )
    return topics_out


def normalize_feed_item(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize a feed/news card into a post record, skipping banner cards."""
    if not isinstance(raw, dict):
        return None
    if raw.get("content_type") == 23 or not raw.get("linkid"):
        return None

    link_id = str(raw["linkid"])
    user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
    create_at = _parse_int_ts(raw.get("create_at"))
    modify_at = _parse_int_ts(raw.get("modify_at"))
    eff_ts = create_at or modify_at

    imgs = [str(u) for u in (raw.get("imgs") or []) if u]

    return {
        "link_id": link_id,
        "title": strip_html(raw.get("title")),
        "description": strip_html(raw.get("description")),
        "author_name": str(user.get("username") or "").strip(),
        "author_id": str(user.get("userid") or raw.get("userid") or "").strip(),
        "create_at": create_at,
        "modify_at": modify_at,
        "published_at": format_timestamp(eff_ts),
        "comment_num": int(raw.get("comment_num") or 0),
        "award_num": int(raw.get("link_award_num") or 0),
        "topics": _normalize_topics(raw.get("topics")),
        "imgs": imgs,
        "has_video": bool(raw.get("has_video")),
        "url": f"https://www.xiaoheihe.cn/app/bbs/link/{link_id}",
    }


def normalize_feed_list(
    result: dict[str, Any],
    *,
    days: int | None = None,
    limit: int | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Normalize a result payload containing `links`, applying optional filters."""
    cutoff: float | None = None
    if days is not None:
        ref = time.time() if now is None else now
        cutoff = ref - max(0, days) * 86400

    items: list[dict[str, Any]] = []
    for raw in result.get("links") or result.get("post_links") or []:
        item = normalize_feed_item(raw)
        if item is None:
            continue
        if cutoff is not None:
            eff_ts = item["create_at"] or item["modify_at"]
            if eff_ts is None or eff_ts < cutoff:
                continue
        items.append(item)
        if limit is not None and len(items) >= limit:
            break
    return items


def normalize_game_info(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize one entry from /game/get_game_infos/ result.base_infos."""
    return {
        "steam_appid": raw.get("steam_appid"),
        "name": str(raw.get("name") or "").strip(),
        "is_free": bool(raw.get("is_free")),
        "genres": [str(g) for g in (raw.get("genres") or []) if g],
        "heybox_price": _normalize_heybox_price(raw.get("heybox_price")),
    }


def normalize_game_detail(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize result payload from /game/get_game_detail/."""
    price_raw = raw.get("price") if isinstance(raw.get("price"), dict) else {}
    price = None
    if price_raw:
        price = {
            "current": price_raw.get("current"),
            "initial": price_raw.get("initial"),
            "discount": price_raw.get("discount"),
            "is_lowest": bool(price_raw.get("is_lowest")),
            "new_lowest": bool(price_raw.get("new_lowest")),
            "lowest_price": price_raw.get("lowest_price"),
            "lowest_discount": price_raw.get("lowest_discount"),
            "deadline_date": price_raw.get("deadline_date") or "",
        }

    meta: dict[str, str] = {}
    for entry in raw.get("menu_v2") or []:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip().rstrip("：:")
        value = str(entry.get("value") or "").strip()
        if title and value:
            meta[title] = value

    tags: list[str] = []
    for tag in raw.get("common_tags") or []:
        if isinstance(tag, dict) and tag.get("name"):
            tags.append(str(tag["name"]))
        elif isinstance(tag, str) and tag.strip():
            tags.append(tag.strip())

    topic_detail = raw.get("topic_detail")
    topic_id = topic_detail.get("topic_id") if isinstance(topic_detail, dict) else None
    steam_appid = raw.get("steam_appid") or raw.get("appid")

    return {
        "appid": raw.get("appid"),
        "steam_appid": steam_appid,
        "name": str(raw.get("name") or "").strip(),
        "name_en": str(raw.get("name_en") or "").strip(),
        "score": raw.get("score"),
        "is_free": bool(raw.get("is_free")),
        "follow_num": raw.get("follow_num"),
        "user_num": raw.get("user_num"),
        "price": price,
        "heybox_price": _normalize_heybox_price(raw.get("heybox_price")),
        "meta": meta,
        "tags": tags,
        "topic_id": topic_id,
        "about": strip_html(raw.get("about_the_game")),
        "steam_url": f"https://store.steampowered.com/app/{steam_appid}/" if steam_appid else "",
    }


# --- Stage 2: Link detail, comments, search, and thread aggregation ---


def parse_link_body(raw_link: dict[str, Any]) -> tuple[str, list[str]]:
    """Extract plain body text and deduplicated image URLs from a link object."""
    text_lines: list[str] = []
    imgs: list[str] = []

    raw_text = raw_link.get("text")
    parsed_blocks: Any = None
    if isinstance(raw_text, list):
        parsed_blocks = raw_text
    elif isinstance(raw_text, str):
        stripped = raw_text.strip()
        if stripped.startswith("["):
            try:
                candidate = json.loads(stripped)
                if isinstance(candidate, list):
                    parsed_blocks = candidate
            except json.JSONDecodeError:
                parsed_blocks = None
        if parsed_blocks is None and stripped:
            text_lines.append(strip_html(stripped))

    if isinstance(parsed_blocks, list):
        for block in parsed_blocks:
            if isinstance(block, str):
                cleaned = strip_html(block)
                if cleaned:
                    text_lines.append(cleaned)
                continue
            if not isinstance(block, dict):
                continue
            btype = str(block.get("type") or "").lower()
            if btype in ("img", "image"):
                url = block.get("url") or block.get("img") or block.get("src")
                if url:
                    imgs.append(str(url))
                desc = block.get("desc") or block.get("caption")
                if desc:
                    text_lines.append(f"[图片说明] {strip_html(str(desc))}")
            elif btype == "video":
                url = block.get("url") or block.get("video_url") or ""
                text_lines.append(f"[视频]{(' ' + str(url)) if url else ''}")
            else:
                txt = block.get("text") or block.get("content") or ""
                cleaned = strip_html(str(txt))
                if cleaned:
                    text_lines.append(cleaned)
                # Some blocks carry inline image URLs without type=img
                for img_key in ("img", "url"):
                    if btype and block.get(img_key) and img_key == "img":
                        imgs.append(str(block[img_key]))

    if not text_lines:
        for fallback_key in ("content", "description"):
            val = raw_link.get(fallback_key)
            if val:
                cleaned = strip_html(str(val))
                if cleaned:
                    text_lines.append(cleaned)
                    break

    for key in ("imgs", "thumbs"):
        vals = raw_link.get(key)
        if isinstance(vals, list):
            for u in vals:
                if isinstance(u, str) and u.strip():
                    imgs.append(u.strip())
                elif isinstance(u, dict) and u.get("url"):
                    imgs.append(str(u["url"]).strip())

    return "\n\n".join(line for line in text_lines if line), _dedup(imgs)


def normalize_link_detail(
    result: dict[str, Any],
    *,
    web_html: str | None = None,
) -> dict[str, Any]:
    """Normalize the post detail payload returned inside /bbs/app/link/tree (+ optional web/view HTML)."""
    link = result.get("link") if isinstance(result.get("link"), dict) else result
    if not isinstance(link, dict):
        link = {}

    link_id = str(link.get("linkid") or link.get("link_id") or "")
    user = link.get("user") if isinstance(link.get("user"), dict) else {}
    create_at = link.get("create_at") if isinstance(link.get("create_at"), (int, float)) else None
    modify_at = link.get("modify_at") if isinstance(link.get("modify_at"), (int, float)) else None
    eff_ts = int(create_at) if create_at else (int(modify_at) if modify_at else None)

    link_body, link_imgs = parse_link_body(link)
    html_body, html_imgs, html_links = parse_web_view_html(web_html)
    body = html_body or link_body
    imgs = _dedup(html_imgs + link_imgs)
    description = strip_html(link.get("description"))
    ext_links = _dedup(html_links + extract_urls(body) + extract_urls(description))

    return {
        "link_id": link_id,
        "title": strip_html(link.get("title")),
        "body": body,
        "description": description,
        "author_name": str(user.get("username") or "").strip(),
        "author_id": str(user.get("userid") or link.get("userid") or "").strip(),
        "ip_location": str(link.get("ip_location") or "").strip(),
        "is_article": bool(link.get("is_article")),
        "create_at": int(create_at) if create_at else None,
        "modify_at": int(modify_at) if modify_at else None,
        "published_at": format_timestamp(eff_ts),
        "comment_num": int(link.get("comment_num") or 0),
        "award_num": int(link.get("link_award_num") or 0),
        "click": int(link.get("click") or 0),
        "topics": _normalize_topics(link.get("topics")),
        "imgs": imgs,
        "external_links": ext_links,
        "url": f"https://www.xiaoheihe.cn/app/bbs/link/{link_id}" if link_id else "",
    }


def normalize_single_comment(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a single comment or sub-comment dict."""
    user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
    reply_user = raw.get("replyuser") if isinstance(raw.get("replyuser"), dict) else None
    if reply_user is None and isinstance(raw.get("reply_user"), dict):
        reply_user = raw.get("reply_user")

    create_at = raw.get("create_at") if isinstance(raw.get("create_at"), (int, float)) else None
    raw_text = raw.get("text") if raw.get("text") is not None else raw.get("content")
    text = strip_html(str(raw_text or ""))

    imgs_raw = raw.get("imgs") or []
    imgs = _dedup(
        [
            str(u["url"]) if isinstance(u, dict) and u.get("url") else str(u)
            for u in imgs_raw
            if (isinstance(u, str) and u.strip()) or (isinstance(u, dict) and u.get("url"))
        ]
    )

    comment_id = str(raw.get("commentid") or raw.get("id") or "")
    parent_id = str(raw.get("parent_id") or raw.get("root_comment_id") or "")
    up_val = raw.get("up")
    if up_val is None:
        up_val = raw.get("support_num") if raw.get("support_num") is not None else raw.get("like_num")

    return {
        "comment_id": comment_id,
        "parent_id": parent_id,
        "author_name": str(user.get("username") or "").strip(),
        "author_id": str(user.get("userid") or raw.get("userid") or "").strip(),
        "reply_to": str((reply_user or {}).get("username") or "").strip(),
        "text": text,
        "imgs": imgs,
        "up": int(up_val or 0),
        "create_at": int(create_at) if create_at else None,
        "published_at": format_timestamp(create_at),
        "ip_location": str(raw.get("ip_location") or "").strip(),
        "floor_num": raw.get("floor_num"),
        "is_author": bool(raw.get("is_link_owner") or raw.get("is_author") or raw.get("is_owner")),
    }


def normalize_comment_groups(
    result: dict[str, Any],
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Normalize grouped comments from /bbs/app/link/tree (or flat comment dicts)."""
    raw_groups = result.get("comments") or []
    out: list[dict[str, Any]] = []

    for entry in raw_groups:
        if not isinstance(entry, dict):
            continue
        nested = entry.get("comment")
        if isinstance(nested, list) and nested:
            root_raw = nested[0] if isinstance(nested[0], dict) else None
            if root_raw is None:
                continue
            root = normalize_single_comment(root_raw)
            subs = [
                normalize_single_comment(sub)
                for sub in nested[1:]
                if isinstance(sub, dict)
            ]
            child_num = int(root_raw.get("child_num") or 0)
            has_more = bool(root_raw.get("has_more"))
            total = entry.get("comment_num")
            if child_num > 0:
                sub_total = max(len(subs), child_num)
            elif isinstance(total, (int, float)):
                sub_total = max(len(subs), int(total) - 1 if int(total) > len(subs) else int(total))
            else:
                sub_total = len(subs)
            root["sub_comments"] = subs
            root["sub_comment_total"] = sub_total
            root["has_more_subs"] = has_more or (sub_total > len(subs))
            root["last_sub_id"] = subs[-1]["comment_id"] if subs else ""
            out.append(root)
        else:
            root = normalize_single_comment(entry)
            sub_list_raw = entry.get("sub_comments") or entry.get("reply_list") or []
            subs = [
                normalize_single_comment(sub)
                for sub in sub_list_raw
                if isinstance(sub, dict)
            ]
            total = entry.get("child_num") or entry.get("sub_comment_num") or entry.get("comment_num")
            sub_total = max(len(subs), int(total or 0))
            root["sub_comments"] = subs
            root["sub_comment_total"] = sub_total
            root["has_more_subs"] = bool(entry.get("has_more")) or (sub_total > len(subs))
            root["last_sub_id"] = subs[-1]["comment_id"] if subs else ""
            out.append(root)

        if limit is not None and len(out) >= limit:
            break
    return out


def normalize_sub_comments(
    result: dict[str, Any],
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Normalize sub-comments returned by /bbs/app/comment/sub/comments."""
    items: list[dict[str, Any]] = []
    for raw in result.get("comments") or []:
        if not isinstance(raw, dict):
            continue
        items.append(normalize_single_comment(raw))
        if limit is not None and len(items) >= limit:
            break
    return items


def _normalize_search_game(info: dict[str, Any]) -> dict[str, Any]:
    appid = info.get("steam_appid") or info.get("appid")
    price_raw = info.get("price") if isinstance(info.get("price"), dict) else {}
    hb_price = _normalize_heybox_price(info.get("heybox_price"))
    return {
        "item_type": "game",
        "appid": appid,
        "name": strip_html(info.get("name")),
        "score": info.get("score"),
        "is_free": bool(info.get("is_free")),
        "price": price_raw or None,
        "heybox_price": hb_price,
        "desc": strip_html(info.get("desc") or info.get("description")),
    }


def normalize_search_result(
    result: dict[str, Any],
    *,
    search_type: str = "general",
    days: int | None = None,
    limit: int | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Normalize mixed search results (link, game, user, topic)."""
    cutoff: float | None = None
    if days is not None:
        ref = time.time() if now is None else now
        cutoff = ref - max(0, days) * 86400

    raw_items = result.get("items") or result.get("links") or result.get("list") or []
    items: list[dict[str, Any]] = []

    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("info"), dict):
            etype = str(entry.get("type") or "").lower()
            info = entry["info"]
        else:
            etype = str(entry.get("type") or "").lower()
            info = entry

        if etype in _SEARCH_UI_TYPES:
            continue

        if etype == "new_game_list":
            for game_entry in info.get("game_list") or []:
                if not isinstance(game_entry, dict):
                    continue
                items.append(_normalize_search_game(game_entry))
                if limit is not None and len(items) >= limit:
                    break
            if limit is not None and len(items) >= limit:
                break
            continue

        # Infer item type when server omits it.
        if not etype:
            if info.get("linkid"):
                etype = "link"
            elif info.get("steam_appid") or (info.get("appid") and info.get("name")):
                etype = "game"
            elif info.get("userid") and info.get("username") and not info.get("title"):
                etype = "user"
            elif info.get("topic_id") and info.get("name"):
                etype = "topic"
            elif search_type in ("link", "game", "user", "topic"):
                etype = search_type

        if etype == "link":
            norm = normalize_feed_item(info)
            if norm is None:
                continue
            if cutoff is not None:
                eff_ts = norm["create_at"] or norm["modify_at"]
                if eff_ts is None or eff_ts < cutoff:
                    continue
            norm["item_type"] = "link"
            items.append(norm)
        elif etype == "game":
            items.append(_normalize_search_game(info))
        elif etype == "user":
            items.append(
                {
                    "item_type": "user",
                    "userid": str(info.get("userid") or info.get("id") or ""),
                    "username": strip_html(info.get("username") or info.get("nickname")),
                    "level": info.get("level"),
                    "desc": strip_html(info.get("desc") or info.get("signature")),
                }
            )
        elif etype == "topic":
            topic_obj = info.get("topic") if isinstance(info.get("topic"), dict) else info
            items.append(
                {
                    "item_type": "topic",
                    "topic_id": topic_obj.get("topic_id"),
                    "name": strip_html(topic_obj.get("name")),
                    "desc": strip_html(topic_obj.get("desc")),
                }
            )
        else:
            items.append(
                {
                    "item_type": etype or "other",
                    "title": strip_html(info.get("title") or info.get("name")),
                    "desc": strip_html(info.get("desc") or info.get("description")),
                }
            )

        if limit is not None and len(items) >= limit:
            break

    return {
        "search_type": search_type,
        "items": items,
        "has_more": bool(result.get("has_more")),
    }


def build_thread_payload(
    client: Any,
    link_id: str | int,
    *,
    comment_limit: int = 20,
    include_owner_only: bool = True,
    expand_sub: bool = True,
    max_sub_expand: int = 5,
) -> dict[str, Any]:
    """Aggregate a post's full body, author follow-ups, comments, and sub-comments."""
    warnings: list[str] = []
    tree_resp = client.get_link_tree(
        link_id,
        page=1,
        limit=comment_limit,
        owner_only=False,
    )
    tree_res = tree_resp.get("result") or {}

    web_html: str | None = None
    if hasattr(client, "get_link_web_view"):
        try:
            web_html = client.get_link_web_view(link_id)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"获取帖子全文失败（已回退摘要）：{exc}")

    post = normalize_link_detail(tree_res, web_html=web_html)
    comments = normalize_comment_groups(tree_res, limit=comment_limit)

    owner_comments: list[dict[str, Any]] = []
    if include_owner_only:
        try:
            owner_resp = client.get_link_tree(
                link_id,
                page=1,
                limit=20,
                owner_only=True,
            )
            owner_comments = normalize_comment_groups(owner_resp.get("result") or {}, limit=20)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"获取楼主回复失败：{exc}")

    if expand_sub:
        expanded = 0
        for grp in comments:
            if expanded >= max_sub_expand:
                break
            cid = grp.get("comment_id") or ""
            subs = grp.get("sub_comments") or []
            total = int(grp.get("sub_comment_total") or 0)
            has_more_subs = bool(grp.get("has_more_subs"))
            if not cid or (not has_more_subs and total <= len(subs)):
                continue
            expanded += 1
            try:
                sub_resp = client.get_sub_comments(cid, lastval=grp.get("last_sub_id") or "")
                extra_subs = normalize_sub_comments(sub_resp.get("result") or {})
                seen_ids = {s["comment_id"] for s in subs if s.get("comment_id")}
                for sub in extra_subs:
                    sid = sub.get("comment_id")
                    if sid and sid in seen_ids:
                        continue
                    subs.append(sub)
                    if sid:
                        seen_ids.add(sid)
                grp["sub_comments"] = subs
                grp["last_sub_id"] = subs[-1]["comment_id"] if subs else ""
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"展开评论 {cid} 楼中楼失败：{exc}")

    return {
        "post": post,
        "owner_comments": owner_comments,
        "comments": comments,
        "warnings": warnings,
    }


# --- Renderers ---


def render_feed_list(items: list[dict[str, Any]], *, heading: str = "") -> str:
    """Render normalized feed items as compact plain text."""
    lines: list[str] = []
    if heading:
        lines.append(heading)
    if not items:
        lines.append("(无结果)")
        return "\n".join(lines)

    for idx, item in enumerate(items, 1):
        title = item["title"] or "(无标题)"
        topics = "/".join(t["name"] for t in item["topics"][:3])
        meta_parts = [f"id={item['link_id']}"]
        if item["published_at"]:
            meta_parts.append(item["published_at"])
        if item["author_name"]:
            meta_parts.append(item["author_name"])
        meta_parts.append(f"赞{item['award_num']} 评{item['comment_num']}")
        if topics:
            meta_parts.append(topics)
        lines.append(f"{idx}. {title}")
        lines.append(f"   {' | '.join(meta_parts)}")
        if item["description"]:
            desc = item["description"].replace("\n", " ").strip()
            if len(desc) > 120:
                desc = desc[:120] + "..."
            lines.append(f"   {desc}")
    return "\n".join(lines)


def _format_price_summary(detail: dict[str, Any]) -> str:
    if detail.get("is_free"):
        return "免费"
    parts: list[str] = []
    price = detail.get("price")
    if price:
        cur = price.get("current")
        ini = price.get("initial")
        disc = price.get("discount")
        seg = f"Steam ¥{cur}"
        if ini and str(ini) != str(cur):
            seg += f"（原价 ¥{ini}"
            if disc:
                seg += f"，-{disc}%"
            seg += "）"
        if price.get("new_lowest"):
            seg += " [新史低]"
        elif price.get("is_lowest"):
            seg += " [平史低]"
        if price.get("lowest_price") is not None:
            low = f"史低 ¥{price['lowest_price']}"
            if price.get("lowest_discount"):
                low += f" (-{price['lowest_discount']}%)"
            seg += f" | {low}"
        if price.get("deadline_date"):
            seg += f" | {price['deadline_date']}"
        parts.append(seg)

    hb = detail.get("heybox_price")
    if hb and hb.get("current_yuan") is not None:
        seg = f"小黑盒 ¥{hb['current_yuan']}"
        if hb.get("coupon_desc"):
            seg += f"（{hb['coupon_desc']}"
            if hb.get("final_price"):
                seg += f"，券后 ¥{hb['final_price']}"
            seg += "）"
        parts.append(seg)

    return "；".join(parts) if parts else "暂无价格信息"


def render_game_detail(detail: dict[str, Any]) -> str:
    """Render normalized game detail as readable plain text."""
    title = detail["name"] or f"appid={detail['appid']}"
    if detail["name_en"]:
        title += f" ({detail['name_en']})"
    lines = [title]

    stats: list[str] = [f"appid={detail['steam_appid'] or detail['appid']}"]
    if detail.get("score"):
        stats.append(f"评分 {detail['score']}")
    if detail.get("topic_id"):
        stats.append(f"topic_id={detail['topic_id']}")
    lines.append(" | ".join(stats))
    lines.append(f"价格: {_format_price_summary(detail)}")

    if detail.get("meta"):
        meta_str = " | ".join(f"{k}: {v}" for k, v in detail["meta"].items())
        lines.append(f"信息: {meta_str}")
    if detail.get("tags"):
        lines.append(f"标签: {' / '.join(detail['tags'][:10])}")
    if detail.get("steam_url"):
        lines.append(f"Steam: {detail['steam_url']}")
    if detail.get("about"):
        about = detail["about"]
        if len(about) > 300:
            about = about[:300] + "..."
        lines.append(f"简介: {about}")
    return "\n".join(lines)


def render_game_infos(items: list[dict[str, Any]]) -> str:
    """Render batch game info list as readable plain text."""
    if not items:
        return "(无结果)"
    lines: list[str] = []
    for item in items:
        name = item["name"] or f"appid={item['steam_appid']}"
        if item["is_free"]:
            price_str = "免费"
        elif item["heybox_price"] and item["heybox_price"].get("current_yuan") is not None:
            hb = item["heybox_price"]
            price_str = f"小黑盒 ¥{hb['current_yuan']}"
            if hb.get("discount"):
                price_str += f" (-{hb['discount']}%)"
            if hb.get("coupon_desc"):
                price_str += f" / {hb['coupon_desc']}"
                if hb.get("final_price"):
                    price_str += f" 券后 ¥{hb['final_price']}"
        else:
            price_str = "暂无价格"
        lines.append(f"- {name} (appid={item['steam_appid']}) | {price_str}")
    return "\n".join(lines)


def render_search_result(parsed: dict[str, Any], *, query: str) -> str:
    """Render normalized search results as compact plain text."""
    items = parsed.get("items") or []
    lines = [f"搜索「{query}」（类型={parsed.get('search_type')}，{len(items)} 条）"]
    if not items:
        lines.append("(无结果)")
        return "\n".join(lines)

    for idx, item in enumerate(items, 1):
        itype = item.get("item_type")
        if itype == "link":
            meta = [f"id={item['link_id']}"]
            if item.get("published_at"):
                meta.append(item["published_at"])
            if item.get("author_name"):
                meta.append(item["author_name"])
            meta.append(f"赞{item.get('award_num', 0)} 评{item.get('comment_num', 0)}")
            lines.append(f"{idx}. [帖子] {item.get('title') or '(无标题)'}")
            lines.append(f"   {' | '.join(meta)}")
            if item.get("description"):
                desc = item["description"].replace("\n", " ").strip()
                lines.append(f"   {desc[:120] + ('...' if len(desc) > 120 else '')}")
        elif itype == "game":
            score = f" | 评分 {item['score']}" if item.get("score") else ""
            lines.append(f"{idx}. [游戏] {item.get('name')} (appid={item.get('appid')}){score}")
            if item.get("is_free"):
                lines.append("   免费")
            elif item.get("heybox_price") and item["heybox_price"].get("current_yuan") is not None:
                hb = item["heybox_price"]
                p = f"小黑盒 ¥{hb['current_yuan']}"
                if hb.get("final_price"):
                    p += f"（券后 ¥{hb['final_price']}）"
                lines.append(f"   {p}")
            elif item.get("price") and item["price"].get("current") is not None:
                lines.append(f"   Steam ¥{item['price']['current']}")
        elif itype == "user":
            lv = f" | Lv.{item['level']}" if item.get("level") is not None else ""
            lines.append(f"{idx}. [用户] {item.get('username')} (userid={item.get('userid')}){lv}")
            if item.get("desc"):
                lines.append(f"   {item['desc'][:100]}")
        elif itype == "topic":
            lines.append(f"{idx}. [话题] {item.get('name')} (topic_id={item.get('topic_id')})")
        else:
            lines.append(f"{idx}. [{itype}] {item.get('title') or item.get('desc') or '(空)'}")
    return "\n".join(lines)


def render_link_detail(detail: dict[str, Any]) -> str:
    """Render normalized post detail as plain text."""
    lines = [detail.get("title") or f"帖子 {detail.get('link_id')}"]
    meta = [f"id={detail.get('link_id')}"]
    if detail.get("author_name"):
        meta.append(detail["author_name"])
    if detail.get("published_at"):
        meta.append(detail["published_at"])
    meta.append(f"赞{detail.get('award_num', 0)} 评{detail.get('comment_num', 0)}")
    if detail.get("topics"):
        meta.append("/".join(t["name"] for t in detail["topics"][:4]))
    lines.append(" | ".join(meta))
    if detail.get("url"):
        lines.append(detail["url"])
    lines.append("")
    lines.append(detail.get("body") or "(无正文)")
    if detail.get("external_links"):
        lines.append("")
        lines.append("外链:")
        for u in detail["external_links"]:
            lines.append(f"- {u}")
    if detail.get("imgs"):
        lines.append("")
        lines.append(f"配图（{len(detail['imgs'])} 张）:")
        for u in detail["imgs"]:
            lines.append(f"- {u}")
    return "\n".join(lines)


def _format_comment_header(c: dict[str, Any]) -> str:
    who = c.get("author_name") or f"uid:{c.get('author_id')}"
    if c.get("is_author"):
        who += " [楼主]"
    if c.get("reply_to"):
        who += f" 回复 {c['reply_to']}"
    parts = [who]
    if c.get("published_at"):
        parts.append(c["published_at"])
    parts.append(f"赞{c.get('up', 0)}")
    if c.get("comment_id"):
        parts.append(f"cid={c['comment_id']}")
    return " | ".join(parts)


def render_comments(comments: list[dict[str, Any]], *, heading: str = "") -> str:
    """Render grouped comments as readable plain text."""
    lines: list[str] = []
    if heading:
        lines.append(heading)
    if not comments:
        lines.append("(无评论)")
        return "\n".join(lines)

    for idx, c in enumerate(comments, 1):
        lines.append(f"{idx}. {_format_comment_header(c)}")
        lines.append(f"   {c.get('text') or '(无文本)'}")
        for img in c.get("imgs") or []:
            lines.append(f"   [图] {img}")
        for sub in c.get("sub_comments") or []:
            lines.append(f"   > {_format_comment_header(sub)}: {sub.get('text') or '(无文本)'}")
    return "\n".join(lines)


def render_sub_comments(items: list[dict[str, Any]], *, root_comment_id: str) -> str:
    """Render sub-comments list as plain text."""
    lines = [f"楼中楼（root_comment_id={root_comment_id}，{len(items)} 条）"]
    if not items:
        lines.append("(无回复)")
        return "\n".join(lines)
    for idx, sub in enumerate(items, 1):
        lines.append(f"{idx}. {_format_comment_header(sub)}")
        lines.append(f"   {sub.get('text') or '(无文本)'}")
    return "\n".join(lines)


def normalize_game_review(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Normalize one entry from /bbs/app/link/game/comments."""
    if not isinstance(raw, dict) or not raw.get("linkid"):
        return None
    link_id = str(raw["linkid"])
    user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
    create_at = _parse_int_ts(raw.get("create_at"))
    modify_at = _parse_int_ts(raw.get("modify_at"))
    eff_ts = create_at or modify_at

    dims: list[dict[str, Any]] = []
    for entry in raw.get("multidimensional_score") or []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("dimension_name") or "").strip()
        if name:
            dims.append({"name": name, "star": entry.get("user_star")})

    up_val = raw.get("up")
    if up_val is None:
        up_val = raw.get("link_award_num")

    return {
        "link_id": link_id,
        "author_name": str(user.get("username") or "").strip(),
        "author_id": str(user.get("userid") or raw.get("userid") or "").strip(),
        "score": raw.get("score"),
        "dimensions": dims,
        "play_state": raw.get("play_state"),
        "description": strip_html(raw.get("description")),
        "create_at": create_at,
        "modify_at": modify_at,
        "published_at": format_timestamp(eff_ts),
        "up": int(up_val or 0),
        "comment_num": int(raw.get("comment_num") or 0),
        "url": f"https://www.xiaoheihe.cn/app/bbs/link/{link_id}",
    }


def normalize_game_reviews(
    result: dict[str, Any],
    *,
    days: int | None = None,
    limit: int | None = None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Normalize game reviews list with optional --days and limit filters."""
    cutoff: float | None = None
    if days is not None:
        ref = time.time() if now is None else now
        cutoff = ref - max(0, days) * 86400

    items: list[dict[str, Any]] = []
    for raw in result.get("links") or []:
        item = normalize_game_review(raw)
        if item is None:
            continue
        if cutoff is not None:
            eff_ts = item["create_at"] or item["modify_at"]
            if eff_ts is None or eff_ts < cutoff:
                continue
        items.append(item)
        if limit is not None and len(items) >= limit:
            break
    return items


def render_game_reviews(items: list[dict[str, Any]], *, appid: str) -> str:
    """Render game reviews as readable plain text."""
    lines = [f"游戏 {appid} 玩家评测（{len(items)} 条）"]
    if not items:
        lines.append("(无评测)")
        return "\n".join(lines)

    for idx, item in enumerate(items, 1):
        meta = [item["author_name"] or f"uid:{item['author_id']}"]
        if item.get("score") is not None:
            meta.append(f"{item['score']}星")
        if item.get("published_at"):
            meta.append(item["published_at"])
        meta.append(f"赞{item['up']} 评{item['comment_num']}")
        meta.append(f"id={item['link_id']}")
        lines.append(f"{idx}. {' | '.join(meta)}")
        if item.get("dimensions"):
            dim_str = " / ".join(f"{d['name']}:{d['star']}" for d in item["dimensions"])
            lines.append(f"   维度: {dim_str}")
        desc = (item.get("description") or "").strip()
        if desc:
            if len(desc) > 300:
                desc = desc[:300] + "..."
            lines.append(f"   {desc}")
    return "\n".join(lines)


def render_thread_md(thread: dict[str, Any]) -> str:
    """Render an aggregated thread payload as clean Markdown for AI reading."""
    post = thread.get("post") or {}
    owner_comments = thread.get("owner_comments") or []
    comments = thread.get("comments") or []
    warnings = thread.get("warnings") or []

    lines = [f"# {post.get('title') or ('帖子 ' + str(post.get('link_id') or ''))}"]
    meta: list[str] = []
    if post.get("link_id"):
        meta.append(f"link_id: `{post['link_id']}`")
    if post.get("author_name"):
        meta.append(f"作者: {post['author_name']}")
    if post.get("published_at"):
        meta.append(f"时间: {post['published_at']}")
    meta.append(f"赞 {post.get('award_num', 0)} / 评 {post.get('comment_num', 0)}")
    if post.get("topics"):
        meta.append("话题: " + " / ".join(t["name"] for t in post["topics"][:5]))
    lines.append(" | ".join(meta))
    if post.get("url"):
        lines.append(f"链接: {post['url']}")

    lines.extend(["", "## 正文", "", post.get("body") or "(无正文)"])

    if post.get("external_links"):
        lines.extend(["", "## 外链", ""])
        for u in post["external_links"]:
            lines.append(f"- {u}")

    if post.get("imgs"):
        lines.extend(["", f"## 配图（{len(post['imgs'])} 张）", ""])
        for u in post["imgs"]:
            lines.append(f"- {u}")

    if owner_comments:
        lines.extend(["", "## 楼主回复", ""])
        for c in owner_comments:
            lines.append(f"- **{_format_comment_header(c)}**")
            lines.append(f"  {c.get('text') or '(无文本)'}")

    lines.extend(["", f"## 评论区（{len(comments)} 条）", ""])
    if not comments:
        lines.append("(无评论)")
    else:
        for idx, c in enumerate(comments, 1):
            lines.append(f"{idx}. **{_format_comment_header(c)}**")
            lines.append(f"   {c.get('text') or '(无文本)'}")
            for img in c.get("imgs") or []:
                lines.append(f"   - [图] {img}")
            for sub in c.get("sub_comments") or []:
                lines.append(f"   > {_format_comment_header(sub)}: {sub.get('text') or '(无文本)'}")

    if warnings:
        lines.extend(["", "## 提示", ""])
        for w in warnings:
            lines.append(f"- {w}")

    return "\n".join(lines)
