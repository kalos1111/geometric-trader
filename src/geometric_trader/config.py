"""Config loader.

- Secrets come from environment variables (pydantic-settings).
- Strategy / engine params come from YAML files under ./config.
- Both can be overridden on the CLI for ad-hoc runs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict


class Secrets(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", env_file=".env", extra="ignore")

    polygon_api_key: str = ""
    anthropic_api_key: str = ""
    gt_log_level: str = "INFO"
    gt_data_cache_dir: str = "./data_cache"


def load_yaml(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"config file not found: {p}")
    with p.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{p} did not parse to a mapping")
    return data


def default_config_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "default.yaml"
