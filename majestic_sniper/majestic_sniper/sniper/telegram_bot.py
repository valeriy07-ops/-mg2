"""Telegram long-polling (getUpdates). Принимает команды только от разрешённых chat_id."""
from __future__ import annotations

import asyncio
import logging

from .commands import handle_command
from .notifier import tg_call

log = logging.getLogger("sniper.tg")


class TelegramBot:
    def __init__(self, token: str, allowed_chat_ids: list[int], engine, poster=None):
        self.token, self.allowed, self.engine, self.poster = token, set(allowed_chat_ids), engine, poster
        self.offset = 0

    async def process_updates(self, updates: list[dict]) -> None:
        for u in updates:
            self.offset = max(self.offset, u["update_id"] + 1)
            msg = u.get("message") or {}
            chat = msg.get("chat", {}).get("id")
            text = msg.get("text", "")
            if not text.startswith("/"):
                continue
            if chat not in self.allowed:
                log.warning("Игнорирую чужой chat_id=%s", chat)
                continue
            reply = handle_command(self.engine, text)
            if reply:
                await tg_call(self.token, "sendMessage", {"chat_id": chat, "text": reply[:4000]},
                              poster=self.poster)

    async def run_forever(self) -> None:
        fails = 0
        while True:
            try:
                r = await tg_call(self.token, "getUpdates", {"offset": self.offset, "timeout": 25},
                                  poster=self.poster)
                await self.process_updates(r.get("result", []))
                fails = 0
            except asyncio.CancelledError:
                raise
            except Exception as e:
                fails += 1
                log.warning("Telegram polling error: %s", e)
                await asyncio.sleep(min(60, 2 ** fails))
