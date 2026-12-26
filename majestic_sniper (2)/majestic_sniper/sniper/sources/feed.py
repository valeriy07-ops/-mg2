"""Универсальный источник объявлений ЛЮБЫХ категорий: JSON по URL или из локального файла.

Это НЕ API Majestic: публичного API объявлений найти не удалось. Адаптер нужен для фида,
который вы вправе использовать (свой экспорт, разрешённый сервис). Поля настраиваются.
Адаптер отдаёт все корректные записи; фильтрацию по серверу и сопоставление с вашими
позициями выполняет движок.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..http import http_get
from ..models import Item, Listing, SourceResult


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
    assume = cfg.get("assume_server", "")
    out: list[Listing] = []
    for i, it in enumerate(items if isinstance(items, list) else []):
        try:
            price = int(float(str(it[f["price"]]).replace(" ", "")))
            key = str(it.get(f.get("model", "model"), "") or it[f.get("name", "name")])
            out.append(Listing(
                id=str(it[f["id"]]), model_key=key, price=price,
                server=str(it.get(f["server"], "") or assume), url=str(it.get(f["url"], "")),
                available=bool(it.get(f["available"], True)), source="feed",
                name=str(it.get(f.get("name", "name"), "") or ""),
                category=str(it.get(f.get("category", "category"), "") or "")))
        except (KeyError, ValueError, TypeError) as e:
            errors.append(f"элемент #{i} пропущен: {e!r}")  # некорректные записи исключаем
    return out, errors


class FeedSource:
    name = "feed"

    def __init__(self, cfg: dict, getter=http_get):
        self.cfg, self._get = cfg, getter

    async def fetch(self, items: list[Item], server: str) -> SourceResult:
        if self.cfg.get("file"):
            payload = json.loads(Path(self.cfg["file"]).read_text(encoding="utf-8"))
        elif self.cfg.get("url"):
            payload = json.loads(await self._get(self.cfg["url"], self.cfg.get("headers")))
        else:
            return SourceResult(errors=["feed: не задан url или file"])
        listings, errors = parse_feed(payload, self.cfg)
        return SourceResult(listings=listings, errors=errors)
