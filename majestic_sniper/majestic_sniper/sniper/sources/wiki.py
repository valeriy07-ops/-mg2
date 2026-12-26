"""Публичная wiki Majestic: таблица «Marketplace pricing data for servers» на странице транспорта.

Что это даёт: агрегаты по серверу (количество объявлений, средняя/мин/макс цена).
Чего это НЕ даёт: отдельные объявления и ссылки на них.
Парсер проверен на тексте страницы, полученном при исследовании; реальный сырой HTML
из окружения разработки получить не удалось (доступ закрыт), поэтому парсер сделан
терпимым к разметке (работает по тексту страницы, а не по CSS-классам).
"""
from __future__ import annotations

import asyncio
import re

try:  # beautifulsoup4 опционален: без него страница чистится регулярками
    from bs4 import BeautifulSoup  # type: ignore
except ImportError:  # pragma: no cover
    BeautifulSoup = None

from ..http import http_get
from ..models import ModelStats, SourceResult, Watch

_MONEY = r"\$\s?(\d{1,3}(?:[\s ,]\d{3})+|\d+)"
_ROW = re.compile(r"([A-Za-z][A-Za-z .'\-]{1,30}?)\s*(\d{1,6})\s*" + _MONEY + r"\s*" + _MONEY + r"\s*" + _MONEY)
_HEADER_END = re.compile(r"Max\.?\s*price", re.I)
_SECTION_END = re.compile(r"Transportation improvements|Cost of upgrades|Доступные винилы", re.I)


def _to_int(s: str) -> int:
    return int(re.sub(r"\D", "", s))


def _page_text(html: str) -> str:
    if "<" in html and ">" in html:
        if BeautifulSoup is not None:
            return BeautifulSoup(html, "html.parser").get_text(" ")
        return re.sub(r"<[^>]+>", " ", html)
    return html


def parse_wiki_stats(html: str, model_key: str) -> list[ModelStats]:
    text = re.sub(r"\s+", " ", _page_text(html).replace(" ", " "))
    h = _HEADER_END.search(text)
    if not h:
        return []
    seg = text[h.end():]
    e = _SECTION_END.search(seg)
    if e:
        seg = seg[:e.start()]
    out = []
    for m in _ROW.finditer(seg):
        server = m.group(1).strip()
        out.append(ModelStats(model_key, server, int(m.group(2)),
                              _to_int(m.group(3)), _to_int(m.group(4)), _to_int(m.group(5))))
    return out


class WikiSource:
    name = "wiki"

    def __init__(self, base_url: str, delay: float = 2.0, getter=http_get):
        self.base_url = base_url if base_url.endswith("/") else base_url + "/"
        self.delay = delay
        self._get = getter

    async def fetch(self, watches: list[Watch], server: str) -> SourceResult:
        res = SourceResult()
        slugged = [w for w in watches if w.wiki_slug]
        for i, w in enumerate(slugged):
            if i:
                await asyncio.sleep(self.delay)  # вежливый темп, без параллельной долбёжки
            html = await self._get(self.base_url + w.wiki_slug)
            rows = parse_wiki_stats(html, w.model_key)
            mine = [r for r in rows if r.server.lower() == server.lower()]
            if mine:
                res.stats.append(mine[0])
            else:
                res.errors.append(f"{w.model_key}: сервер «{server}» не найден в таблице wiki "
                                  f"(строк разобрано: {len(rows)})")
        return res
