"""Минимальный HTTP-клиент на stdlib (запросы выполняются в потоке, чтобы не блокировать asyncio).

Намеренно НЕ обходит защиту сайтов: при 403/429/503 бросает BlockedError, и сканер
делает паузу и сообщает об этом, а не пытается маскироваться.
"""
from __future__ import annotations

import asyncio
import urllib.error
import urllib.request

USER_AGENT = "MajesticMarketWatcher/1.0 (personal price monitor; contact: owner)"


class HttpError(Exception):
    def __init__(self, status: int, msg: str = ""):
        super().__init__(f"HTTP {status} {msg}".strip())
        self.status = status


class BlockedError(HttpError):
    """Сайт ограничил доступ (403/429/503) — повторять агрессивно нельзя."""


def _get_sync(url: str, headers: dict | None, timeout: float) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode(r.headers.get_content_charset() or "utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        cls = BlockedError if e.code in (403, 429, 503) else HttpError
        raise cls(e.code, str(e.reason)) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HttpError(0, f"сетевая ошибка: {e}") from e


async def http_get(url: str, headers: dict | None = None, timeout: float = 20) -> str:
    return await asyncio.to_thread(_get_sync, url, headers, timeout)
