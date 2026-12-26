"""Загрузка конфигурации (config.json) + переменные окружения."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

DEFAULTS: dict = {
    "server": "New York",
    "scan_interval_sec": 60,          # нижняя граница 30 сек, см. MIN_INTERVAL
    "budget": 0,                      # 0 = без ограничения
    "max_alerts_per_session": 20,
    "alerts_enabled": True,
    "db_path": "sniper.db",
    "telegram": {"token": "", "allowed_chat_ids": []},
    "sources": {
        "wiki": {
            "enabled": True,
            "base_url": "https://wiki.majestic-rp.ru/en/vehicles/",
            "delay_between_requests_sec": 2.0,
        },
        # Разрешённый вам фид объявлений (URL с JSON или локальный файл).
        # Публичного API у Majestic RP Market найти не удалось, поэтому поле пустое.
        "feed": {
            "enabled": False,
            "url": "",
            "file": "",
            "headers": {},
            "items_path": "",         # напр. "data.items"
            "fields": {"id": "id", "model": "model", "price": "price",
                       "server": "server", "url": "url", "available": "available"},
        },
    },
    "analysis": {"history_days": 7, "suspicious_ratio": 0.25, "min_discount_pct": 0},
}

MIN_INTERVAL = 30


def _merge(base: dict, extra: dict) -> dict:
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_config(path: str | os.PathLike = "config.json") -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    p = Path(path)
    if p.exists():
        _merge(cfg, json.loads(p.read_text(encoding="utf-8")))
    env_token = os.environ.get("TELEGRAM_TOKEN")
    if env_token:
        cfg["telegram"]["token"] = env_token
    cfg["scan_interval_sec"] = max(MIN_INTERVAL, int(cfg["scan_interval_sec"]))
    return cfg
