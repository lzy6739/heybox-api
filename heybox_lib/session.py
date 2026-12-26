"""Read-only XiaoHeiHe (Heybox) session persistence helpers (mode 0600)."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any

_INVALID_VALUES = frozenset({"", "deleted", "expired", "null", "none", "undefined"})
_JS_UNICODE_RE = re.compile(r"%u([0-9a-fA-F]{4})")


def _unescape_js_unicode(text: str) -> str:
    """Decode JS escape() %uXXXX sequences before standard percent-unquoting."""
    converted = _JS_UNICODE_RE.sub(lambda m: chr(int(m.group(1), 16)), text)
    return urllib.parse.unquote(converted)


def is_valid_cookie_value(val: str | None) -> bool:
    """Return True if a cookie value looks populated and not a sentinel."""
    if val is None:
        return False
    return str(val).strip().lower() not in _INVALID_VALUES


def sanitize_cookie(cookie: str) -> str:
    """Normalize a Cookie header string by stripping whitespace and deduplicating keys."""
    entries: list[str] = []
    seen: set[str] = set()
    for part in str(cookie or "").split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name = part.split("=", 1)[0].strip()
        if not name or name in seen:
            continue
        seen.add(name)
        entries.append(part)
    return "; ".join(entries)


def parse_cookie(cookie: str) -> dict[str, str]:
    """Parse a Cookie header string into a key-value dict."""
    out: dict[str, str] = {}
    for part in sanitize_cookie(cookie).split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        name, _, val = part.partition("=")
        name = name.strip()
        if name:
            out[name] = val.strip()
    return out


def extract_session_meta(cookie: str) -> tuple[str, str, str]:
    """Extract (pkey, heybox_id, nickname) from a Cookie string."""
    parsed = parse_cookie(cookie)
    pkey = parsed.get("pkey") or parsed.get("user_pkey") or ""
    if not is_valid_cookie_value(pkey):
        pkey = ""
    heybox_id = parsed.get("heybox_id") or parsed.get("user_heybox_id") or ""
    if not is_valid_cookie_value(heybox_id) or heybox_id.strip() == "0":
        heybox_id = ""
    raw_nick = parsed.get("nickname") or ""
    nickname = _unescape_js_unicode(raw_nick).strip() if is_valid_cookie_value(raw_nick) else ""
    return pkey.strip(), heybox_id.strip(), nickname


def load_session(session_file: str | Path) -> dict[str, Any] | None:
    """Load persisted session JSON if present and containing a valid pkey."""
    path = Path(session_file)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict):
        return None
    cookie = sanitize_cookie(str(data.get("cookie") or ""))
    pkey, parsed_id, parsed_nick = extract_session_meta(cookie)
    if not pkey:
        return None
    stored_nick = str(data.get("nickname") or "")
    if "%u" in stored_nick:
        stored_nick = _unescape_js_unicode(stored_nick).strip()
    return {
        "saved_at": data.get("saved_at", 0),
        "heybox_id": str(data.get("heybox_id") or parsed_id or ""),
        "nickname": str(stored_nick or parsed_nick or ""),
        "cookie": cookie,
    }


def save_session(
    session_file: str | Path,
    cookie: str,
    *,
    heybox_id: str = "",
    nickname: str = "",
) -> dict[str, Any]:
    """Save session cookie to disk with strict 0600 permissions."""
    clean_cookie = sanitize_cookie(cookie)
    pkey, parsed_id, parsed_nick = extract_session_meta(clean_cookie)
    if not pkey:
        raise ValueError("Cookie 中缺少有效的 pkey / user_pkey，拒绝保存无效会话")

    record = {
        "saved_at": time.time(),
        "heybox_id": str(heybox_id or parsed_id or ""),
        "nickname": str(nickname or parsed_nick or ""),
        "cookie": clean_cookie,
    }
    path = Path(session_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(record, ensure_ascii=False, indent=2)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(payload)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return record


def clear_session(session_file: str | Path) -> bool:
    """Remove local session file if it exists; return True if a file was removed."""
    path = Path(session_file)
    if path.exists():
        path.unlink()
        return True
    return False
