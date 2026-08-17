"""Загрузка конфигов. Никаких значений по умолчанию в коде — всё в YAML."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

# .env лежит в корне репозитория, а пайплайн запускается из pipeline/.
# Без этой загрузки заполненный .env не читает никто, и первый же запуск
# падает на «не задана переменная окружения SUPABASE_URL».
# override=False принципиально: в GitHub Actions файла нет вовсе, там всё
# приходит из секретов, и перебивать их файлом нельзя.
_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
if _ENV_FILE.exists():
    load_dotenv(_ENV_FILE, override=False)


def _load(name: str) -> dict[str, Any]:
    path = CONFIG_DIR / name
    if not path.exists():
        raise FileNotFoundError(f"нет конфига {path}")
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass(frozen=True)
class Config:
    settings: dict[str, Any] = field(default_factory=dict)
    steam: dict[str, Any] = field(default_factory=dict)
    reddit: dict[str, Any] = field(default_factory=dict)
    scoring: dict[str, Any] = field(default_factory=dict)
    taxonomy: dict[str, Any] = field(default_factory=dict)

    @property
    def stages(self) -> dict[str, bool]:
        return self.settings.get("stages", {})

    @property
    def limits(self) -> dict[str, Any]:
        return self.settings.get("limits", {})


@lru_cache(maxsize=1)
def load_config() -> Config:
    return Config(
        settings=_load("settings.yaml"),
        steam=_load("steam.yaml"),
        reddit=_load("reddit.yaml"),
        scoring=_load("scoring.yaml"),
        taxonomy=_load("taxonomy.yaml"),
    )


def env(name: str, *, required: bool = True, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if required and not value:
        raise RuntimeError(
            f"не задана переменная окружения {name} — см. .env.example"
        )
    return value or ""
