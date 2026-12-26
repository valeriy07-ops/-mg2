"""Форматирование уведомлений (единый формат для всех категорий)."""
from __future__ import annotations

from .analysis import fmt_num


def format_deal(*, category: str, title: str, price: int, server: str, url: str = "",
                average: int | None = None, benefit_pct: float | None = None, median: int | None = None,
                sample: int = 0, target_hit: bool = False, is_aggregate: bool = False,
                extras: list[str] | None = None) -> str:
    lines = ["🔥 НАЙДЕНО ВЫГОДНОЕ ПРЕДЛОЖЕНИЕ!", ""]
    lines += [f"Категория: {category or '—'}", f"Объект: {title}", f"Цена: {fmt_num(price)}"]
    if average:
        lines.append(f"Средняя цена: {fmt_num(average)}")
    if median:
        lines.append(f"Медиана: {fmt_num(median)}" + (f" (по {sample} объявлениям)" if sample else ""))
    if benefit_pct is not None:
        lines.append(f"Выгода относительно средней цены: {benefit_pct:g}%")
    lines += ["", f"Сервер: {server}"]
    label = "Страница объекта (wiki)" if is_aggregate else "Ссылка на объявление"
    lines.append(f"{label}: {url}" if url else f"{label}: нет — откройте маркет в игре")
    if is_aggregate:
        lines.append("ℹ️ Это минимум по серверу из агрегированной статистики, а не конкретное объявление.")
    tail = (["🎯 Желаемая цена достигнута"] if target_hit else []) + list(extras or [])
    if tail:
        lines += [""] + tail
    return "\n".join(lines)
