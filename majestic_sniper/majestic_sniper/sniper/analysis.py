"""Анализ рынка: эталонная цена, фильтр подозрительных цен, оценка выгодности."""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field

from .models import Listing, ModelStats, Watch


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


def reference_price(history: list[ModelStats], latest: ModelStats | None) -> int | None:
    """Эталон рынка: свежая средняя цена (wiki); иначе медиана средних из истории."""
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
    discount_pct: float | None = None
    target_hit: bool = False
    reasons: list[str] = field(default_factory=list)


def evaluate_price(price: int, watch: Watch, reference: int | None, *, suspicious_ratio: float = 0.25,
                   min_discount_pct: float = 0.0, available: bool = True) -> Verdict:
    v = Verdict(False, price, reference)
    if not available:
        v.reasons.append("объявление недоступно")
        return v
    if is_suspicious(price, reference, suspicious_ratio):
        v.reasons.append("подозрительная цена (исключено)")
        return v
    if price > watch.max_price:
        v.reasons.append("цена выше лимита")
        return v
    if reference:
        v.discount_pct = round((reference - price) / reference * 100, 1)
        if v.discount_pct < min_discount_pct:
            v.reasons.append(f"скидка {v.discount_pct}% меньше порога {min_discount_pct}%")
            return v
    v.target_hit = watch.target_price > 0 and price <= watch.target_price
    v.ok = True
    return v


def stats_signal(prev: ModelStats | None, cur: ModelStats, watch: Watch, reference: int | None, *,
                 suspicious_ratio: float = 0.25) -> Verdict:
    """Сигнал по агрегатам: минимальная цена на сервере опустилась в зону интереса."""
    v = evaluate_price(cur.min, watch, reference if reference else cur.avg,
                       suspicious_ratio=suspicious_ratio)
    if v.ok and prev is not None and cur.min >= prev.min:
        v.ok = False
        v.reasons.append("минимум не снизился с прошлого скана")
    return v
