"""Универсальный источник объявлений: JSON по URL или из локального файла.

Это НЕ API Majestic: публичного API объявлений найти не удалось. Адаптер нужен для фида,
который вы вправе использовать (свой экспорт, разрешённый сервис). Поля настраиваются.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..http import http_get
from ..models import Listing, SourceResult, Watch


def _dig(obj, path: str):
    for part in filter(None, path.split(".")):
        obj = obj[int(part)] if isinstance(obj, list) else obj[part]
    return obj


def parse_feed(payload, cfg: dict) -> tuple[list[Listing], list[str]]:
    errors: list[str] = []
    try:
        items = _dig(payload, cfg.get("items_path", ""))
    except (KeyError, IndexError, ValueError, TypeError):
        return [], [f"items_path «{cfg.get('items_path')}» не найден в ответе"]
    f = cfg["fields"]
    out: list[Listing] = []
    for i, it in enumerate(items if isinstance(items, list) else []):
        try:
            price = int(float(str(it[f["price"]]).replace(" ", "")))
            out.append(Listing(
                id=str(it[f["id"]]), model_key=str(it[f["model"]]), price=price,
                server=str(it.get(f["server"], "")), url=str(it.get(f["url"], "")),
                available=bool(it.get(f["available"], True)), source="feed"))
        except (KeyError, ValueError, TypeError) as e:
            errors.append(f"элемент #{i} пропущен: {e!r}")  # некорректные записи исключаем
    return out, errors


class FeedSource:
    name = "feed"

    def __init__(self, cfg: dict, getter=http_get):
        self.cfg, self._get = cfg, getter

    async def fetch(self, watches: list[Watch], server: str) -> SourceResult:
        if self.cfg.get("file"):
            payload = json.loads(Path(self.cfg["file"]).read_text(encoding="utf-8"))
        elif self.cfg.get("url"):
            payload = json.loads(await self._get(self.cfg["url"], self.cfg.get("headers")))
        else:
            return SourceResult(errors=["feed: не задан url или file"])
        listings, errors = parse_feed(payload, self.cfg)
        keys = {w.model_key.lower() for w in watches}
        listings = [l for l in listings if l.model_key.lower() in keys
                    and (not l.server or l.server.lower() == server.lower())]
        return SourceResult(listings=listings, errors=errors)
