"""Сборка приложения и запуск фоновых задач (используется и CLI, и GUI)."""
from __future__ import annotations

import asyncio
import logging
import logging.handlers
from pathlib import Path

from .config import load_config
from .db import Database
from .engine import Engine
from .notifier import LogNotifier, MultiNotifier, TelegramNotifier
from .sources.feed import FeedSource
from .sources.wiki import WikiSource
from .telegram_bot import TelegramBot


def setup_logging(log_dir: str = "logs") -> None:
    Path(log_dir).mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(Path(log_dir) / "sniper.log", maxBytes=2_000_000,
                                              backupCount=3, encoding="utf-8")
    sh = logging.StreamHandler()
    for h in (fh, sh):
        h.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers[:] = [fh, sh]


def build(config_path: str = "config.json"):
    cfg = load_config(config_path)
    db = Database(cfg["db_path"])
    sources = []
    w = cfg["sources"]["wiki"]
    if w["enabled"]:
        sources.append(WikiSource(w["base_url"], w["delay_between_requests_sec"]))
    f = cfg["sources"]["feed"]
    if f["enabled"]:
        sources.append(FeedSource(f))
    tg = cfg["telegram"]
    notifiers = [LogNotifier()]
    if tg["token"] and tg["allowed_chat_ids"]:
        notifiers.append(TelegramNotifier(tg["token"], tg["allowed_chat_ids"]))
    engine = Engine(cfg, db, sources, MultiNotifier(*notifiers))
    bot = TelegramBot(tg["token"], tg["allowed_chat_ids"], engine) if tg["token"] and tg["allowed_chat_ids"] else None
    return cfg, db, engine, bot


async def run_all(engine: Engine, bot: TelegramBot | None) -> None:
    tasks = [asyncio.create_task(engine.run_forever())]
    if bot:
        tasks.append(asyncio.create_task(bot.run_forever()))
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:
            t.cancel()
