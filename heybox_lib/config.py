"""Configuration loading for heybox-api."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_config() -> dict[str, Any]:
    """Load config with priority: env vars > config file > defaults."""
    defaults: dict[str, Any] = {
        "session_file": str(REPO_ROOT / ".heybox_session.json"),
        "proxy": None,
        "min_interval": 0.5,
        "timeout": 15.0,
    }

    for path in (
        Path.cwd() / "heybox-api.json",
        Path.home() / ".config" / "heybox-api" / "config.json",
    ):
        if path.exists():
            try:
                user_cfg = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(user_cfg, dict):
                    defaults.update(user_cfg)
            except (json.JSONDecodeError, OSError):
                pass
            break

    for key in list(defaults):
        env_key = f"HEYBOX_{key.upper()}"
        if env_key in os.environ:
            val = os.environ[env_key]
            if key in ("min_interval", "timeout"):
                defaults[key] = float(val)
            else:
                defaults[key] = val

    if defaults.get("proxy") == "":
        defaults["proxy"] = None

    return defaults
