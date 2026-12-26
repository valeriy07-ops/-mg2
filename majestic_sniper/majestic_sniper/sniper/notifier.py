"""Уведомления: Telegram Bot API (stdlib) + консоль/лог."""
from __future__ import annotations

import asyncio
import json
import logging
import urllib.error
import urllib.request

log = logging.getLogger("sniper.notify")
API = "https://api.telegram.org/bot{token}/{method}"


def _post_sync(url: str, payload: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


async def tg_call(token: str, method: str, payload: dict, timeout: float = 35, poster=None) -> dict:
    poster = poster or _post_sync
    return await asyncio.to_thread(poster, API.format(token=token, method=method), payload, timeout)


class LogNotifier:
    async def send(self, text: str) -> None:
        log.info("NOTIFY: %s", text.replace("\n", " | "))


class TelegramNotifier:
    def __init__(self, token: str, chat_ids: list[int], poster=None):
        self.token, self.chat_ids, self.poster = token, list(chat_ids), poster

    async def send(self, text: str) -> None:
        for chat in self.chat_ids:
            try:
                await tg_call(self.token, "sendMessage",
                              {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": False},
                              poster=self.poster)
            except (urllib.error.URLError, OSError, ValueError) as e:
                log.warning("Telegram send failed: %s", e)


class MultiNotifier:
    def __init__(self, *notifiers):
        self.notifiers = notifiers

    async def send(self, text: str) -> None:
        for n in self.notifiers:
            await n.send(text)
