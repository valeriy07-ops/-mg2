"""Загрузка конфигурации (config.json) + переменные окружения."""
from __future__ import annotations

import copy
import json
import logging
import os
from pathlib import Path

log = logging.getLogger("sniper.config")

DEFAULT_SERVER = "Orlando"

DEFAULTS: dict = {
    "default_server": DEFAULT_SERVER,  # основной сервер; ручная смена — в окне или командой /server
    "scan_interval_sec": 60,           # нижняя граница 30 сек, см. MIN_INTERVAL
    "budget": 0,                       # общий бюджет, 0 = без ограничения
    "max_alerts_per_session": 20,
    "alerts_enabled": True,
    "db_path": "sniper.db",
    "telegram": {"token": "", "allowed_chat_ids": []},
    "sources": {
        "wiki": {
            "enabled": True,
            "base_url": "https://wiki.majestic-rp.ru/en/",
            "delay_between_requests_sec": 2.0,
        },
        # Разрешённый вам фид объявлений любых категорий (URL с JSON или локальный файл).
        # Публичного API у Majestic RP Market найти не удалось, поэтому поле пустое.
        "feed": {
            "enabled": False,
            "url": "",
            "file": "",
            "headers": {},
            "items_path": "",          # напр. "data.items"
            "assume_server": "",       # сервер для записей без поля server ('' = такие записи отбрасываются)
            "fields": {"id": "id", "model": "model", "name": "name", "category": "category",
                       "price": "price", "server": "server", "url": "url", "available": "available"},
        },
    },
    "analysis": {
        "history_days": 7,
        "suspicious_ratio": 0.25,
        "min_discount_pct": 0,
        "min_samples": 3,              # минимум объявлений в выборке для «средней/медианной» цены
        "min_stats_quantity": 3,       # wiki-строки с меньшим числом объявлений считаем ненадёжными
    },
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
        user = json.loads(p.read_text(encoding="utf-8"))
        legacy_server = user.pop("server", None)  # ключ версии 1: был шаблонным «New York»
        if legacy_server:
            log.warning("config.json: устаревший ключ «server» (%s) игнорируется. Основной сервер — %s; "
                        "сменить его можно в окне/командой /server либо ключом default_server.",
                        legacy_server, cfg["default_server"])
        _merge(cfg, user)
    env_token = os.environ.get("TELEGRAM_TOKEN")
    if env_token:
        cfg["telegram"]["token"] = env_token
    cfg["scan_interval_sec"] = max(MIN_INTERVAL, int(cfg["scan_interval_sec"]))
    # совместимость: в версии 1 base_url заканчивался на 'vehicles/'
    b = cfg["sources"]["wiki"]["base_url"].rstrip("/")
    if b.endswith("/vehicles"):
        b = b[: -len("/vehicles")]
    cfg["sources"]["wiki"]["base_url"] = b + "/"
    return cfg
