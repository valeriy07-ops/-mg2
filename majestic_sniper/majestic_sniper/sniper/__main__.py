"""Запуск: python -m sniper [--nogui] [--config config.json]"""
from __future__ import annotations

import argparse
import asyncio
import logging

from .app import build, run_all, setup_logging


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--nogui", action="store_true", help="консольный режим (без окна)")
    ap.add_argument("--config", default="config.json")
    a = ap.parse_args()
    setup_logging()
    cfg, db, engine, bot = build(a.config)
    if not bot:
        logging.getLogger("sniper").warning("Telegram не настроен (token/allowed_chat_ids) — только лог и GUI")
    if a.nogui:
        try:
            asyncio.run(run_all(engine, bot))
        except KeyboardInterrupt:
            pass
    else:
        from .gui import run_gui
        run_gui(cfg, db, engine, bot)


if __name__ == "__main__":
    main()
