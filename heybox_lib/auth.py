"""Offline web request signing for XiaoHeiHe (Heybox).

Matches the live web client algorithm observed on www.xiaoheihe.cn (v1.2.99).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any

WEB_VERSION = "999.0.4"
HKEY_ALPHABET = "AB45STUVWZEFGJ6CH01D237IXYPQRKLMN89"
HKEY_TIME_OFFSET = 1  # ks[3] == "g" -> HM.g(e, t, r) = Tr(e, t + 1, r)
RND15_SECRET = "Z7mFG4tQp9Ws2LxB8H"


def _r8(val: int) -> int:
    return ((val << 1) ^ 27) & 255 if (val & 128) else (val << 1) & 255


def _hc(val: int) -> int:
    return _r8(val) ^ val


def _if(val: int) -> int:
    return _hc(_r8(val))


def _zh(val: int) -> int:
    return _if(_hc(_r8(val)))


def _ag(val: int) -> int:
    return _zh(val) ^ _if(val) ^ _hc(val)


def _mix_bytes(arr: list[int]) -> list[int]:
    """Mix first 4 bytes using GF(2^8) matrix; preserve remaining bytes."""
    out = list(arr)
    t0 = _ag(out[0]) ^ _zh(out[1]) ^ _if(out[2]) ^ _hc(out[3])
    t1 = _hc(out[0]) ^ _ag(out[1]) ^ _zh(out[2]) ^ _if(out[3])
    t2 = _if(out[0]) ^ _hc(out[1]) ^ _ag(out[2]) ^ _zh(out[3])
    t3 = _zh(out[0]) ^ _if(out[1]) ^ _hc(out[2]) ^ _ag(out[3])
    out[0], out[1], out[2], out[3] = t0, t1, t2, t3
    return out


def _map_chars(text: str, alphabet: str) -> str:
    length = len(alphabet)
    return "".join(alphabet[ord(ch) % length] for ch in text)


def _interleave(parts: list[str]) -> str:
    max_len = max((len(p) for p in parts), default=0)
    out: list[str] = []
    for idx in range(max_len):
        for part in parts:
            if idx < len(part):
                out.append(part[idx])
    return "".join(out)


def normalize_path(path: str) -> str:
    """Normalize an API path with leading and trailing slashes."""
    segments = [p for p in path.split("/") if p]
    if not segments:
        return "/"
    return "/" + "/".join(segments) + "/"


def gen_nonce() -> str:
    """Generate a 32-character uppercase hex nonce."""
    raw = f"{int(time.time())}{time.time_ns()}{secrets.token_hex(16)}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest().upper()


def gen_hkey(
    path: str,
    ts: int,
    nonce: str,
    *,
    time_offset: int = HKEY_TIME_OFFSET,
) -> str:
    """Generate the 7-character web hkey signature."""
    norm = normalize_path(path)
    part_time = _map_chars(str(ts + time_offset), HKEY_ALPHABET[:-2])
    part_path = _map_chars(norm, HKEY_ALPHABET)
    part_nonce = _map_chars(nonce, HKEY_ALPHABET)
    interleaved = _interleave([part_time, part_path, part_nonce])[:20]
    digest = hashlib.md5(interleaved.encode("utf-8")).hexdigest()
    suffix_num = sum(_mix_bytes([ord(ch) for ch in digest[-6:]])) % 100
    suffix = f"{suffix_num:02d}"
    prefix = _map_chars(digest[:5], HKEY_ALPHABET[:-4])
    return prefix + suffix


def gen_rnd15(ts: int, nonce: str) -> str:
    """Generate the _rnd v15 HMAC-SHA256 token."""
    msg = f"{RND15_SECRET}{nonce}{ts}:{nonce}".encode("utf-8")
    sig = hmac.new(RND15_SECRET.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"15:{sig}"


def sign_params(
    path: str,
    *,
    ts: int | None = None,
    nonce: str | None = None,
    rnd: str | None = None,
) -> dict[str, Any]:
    """Return signed common query parameters for api.xiaoheihe.cn GET requests."""
    if ts is None:
        ts = int(time.time())
    if nonce is None:
        nonce = gen_nonce()

    params: dict[str, Any] = {
        "os_type": "web",
        "app": "heybox",
        "x_app": "heybox_website",
        "x_client_type": "web",
        "x_os_type": "Windows",
        "version": WEB_VERSION,
        "hkey": gen_hkey(path, ts, nonce),
        "_time": ts,
        "nonce": nonce,
    }
    if rnd == "15":
        params["_rnd"] = gen_rnd15(ts, nonce)
    elif rnd == "16":
        raise NotImplementedError("RND16 (AES-GCM) signing is not enabled in Stage 1")
    elif rnd is not None:
        raise ValueError(f"Unsupported rnd version: {rnd!r}")
    return params
