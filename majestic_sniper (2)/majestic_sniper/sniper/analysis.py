"""Анализ рынка: статистика выборки, эталонная цена, фильтры, оценка выгодности.

Принцип: сравниваем только сопоставимое. Выборка для эталона берётся строго по тройке
(сервер, категория, объект) — см. Database.market_sample. Разные товары между собой не сравниваются.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field

from .models import Item, ModelStats


def parse_price(text: str) -> int:
    """'5 000 000' / '5000000' / '5m' / '4.5kk' / '800k' -> int. ValueError при ошибке."""
    t = str(text).strip().lower().replace("$", "").replace(" ", "").replace(" ", "")
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)(kk|m|k)?", t)
    if not m:
        raise ValueError(f"не удалось разобрать цену: {text!r}")
    num = float(m.group(1).replace(",", "."))
    mult = {"kk": 1_000_000, "m": 1_000_000, "k": 1_000, None: 1}[m.group(2)]
    return int(round(num * mult))


def fmt(n: int | None) -> str:
    return "—" if n is None else f"${n:,}".replace(",", " ")


def fmt_num(n: int | None) -> str:
    """Число с пробелами без знака валюты: 5 000 000 (формат уведомлений)."""
    return "—" if n is None else f"{n:,}".replace(",", " ")


@dataclass
class MarketStats:
    n: int
    min: int
    avg: int
    median: int


def market_stats(prices: list[int]) -> MarketStats | None:
    p = [x for x in prices if x > 0]
    if not p:
        return None
    return MarketStats(len(p), min(p), int(statistics.mean(p)), int(statistics.median(p)))


def reference_price(history: list[ModelStats], latest: ModelStats | None) -> int | None:
    """Эталон по wiki: свежая средняя цена; иначе медиана средних из истории."""
    if latest and latest.avg > 0:
        return latest.avg
    avgs = [h.avg for h in history if h.avg > 0]
    return int(statistics.median(avgs)) if avgs else None


def is_suspicious(price: int, reference: int | None, ratio: float) -> bool:
    """Некорректная/подозрительная цена: <=0 или нереально низкая относительно рынка."""
    if price <= 0:
        return True
    return reference is not None and price < reference * ratio


@dataclass
class Verdict:
    ok: bool
    price: int
    reference: int | None = None
    median: int | None = None
    sample: int = 0
    discount_pct: float | None = None
    target_hit: bool = False
    reasons: list[str] = field(default_factory=list)


def evaluate_price(price: int, item: Item, reference: int | None, *, suspicious_ratio: float = 0.25,
                   min_discount_pct: float = 0.0, available: bool = True, median: int | None = None,
                   sample: int = 0) -> Verdict:
    """Единая оценка для любой категории. Настройки позиции (item.min_discount_pct, item.min_price)
    имеют приоритет над общими."""
    v = Verdict(False, price, reference, median, sample)
    if not available:
        v.reasons.append("объявление недоступно")
        return v
    if is_suspicious(price, reference, suspicious_ratio):
        v.reasons.append("подозрительная цена (исключено)")
        return v
    if item.min_price and price < item.min_price:
        v.reasons.append("ниже минимальной цены позиции (исключено)")
        return v
    if item.max_price and price > item.max_price:
        v.reasons.append("цена выше лимита")
        return v
    need = item.min_discount_pct or min_discount_pct
    if reference:
        v.discount_pct = round((reference - price) / reference * 100, 1)
        if need and v.discount_pct < need:
            v.reasons.append(f"скидка {v.discount_pct}% меньше порога {need}%")
            return v
    elif need:
        v.reasons.append("нет рыночной цены для проверки скидки")
        return v
    v.target_hit = item.target_price > 0 and price <= item.target_price
    v.ok = True
    return v


def stats_signal(prev: ModelStats | None, cur: ModelStats, item: Item, reference: int | None, *,
                 suspicious_ratio: float = 0.25, min_quantity: int = 1) -> Verdict:
    """Сигнал по агрегатам wiki: минимальная цена на сервере снизилась в зону интереса."""
    if cur.quantity < min_quantity:
        return Verdict(False, cur.min, reference, reasons=[
            f"мало объявлений в статистике ({cur.quantity} < {min_quantity}) — данные ненадёжны"])
    v = evaluate_price(cur.min, item, reference if reference else cur.avg, suspicious_ratio=suspicious_ratio)
    if v.ok and prev is not None and cur.min >= prev.min:
        v.ok = False
        v.reasons.append("минимум не снизился с прошлого скана")
    return v
