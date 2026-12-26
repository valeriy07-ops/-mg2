"""Универсальные структуры данных: Item (отслеживаемый объект любой категории), Listing, ModelStats."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field


def norm(s: str) -> str:
    """Нормализация названий для сравнения: регистр, пробелы, дефисы/подчёркивания."""
    return re.sub(r"[\s_\-]+", " ", str(s)).strip().lower()


@dataclass
class Item:
    """Отслеживаемый объект. Не привязан к транспорту: категория — свободная строка из БД.

    key        — идентификатор (для wiki: 'car/m7g70'; для фида: название/ID товара; '*' — любой
                 товар категории, каждый сравнивается только с самим собой).
    server     — '' = использовать общий сервер программы (по умолчанию Orlando).
    source_ref — путь страницы на wiki (например 'vehicles/car/m7g70'), если у объекта есть такая страница.
    """
    model_key: str
    max_price: int
    target_price: int = 0
    enabled: bool = True
    name: str = ""
    category: str = ""
    server: str = ""
    min_discount_pct: float = 0.0
    min_price: int = 0           # дешевле — считаем подозрительным и исключаем
    budget: int = 0              # индивидуальный бюджет позиции (0 = без лимита)
    source_ref: str = ""
    auto_buy: bool = False       # пожелание; действует только если есть официальный механизм

    @property
    def key(self) -> str:
        return self.model_key

    @property
    def title(self) -> str:
        return self.name or self.model_key

    @property
    def wiki_slug(self) -> str | None:  # совместимость со старым кодом
        if self.source_ref:
            return self.source_ref
        return "vehicles/" + self.model_key if "/" in self.model_key else None  # формат версии 1

    @property
    def is_wildcard(self) -> bool:
        return self.model_key == "*"


Watch = Item  # обратная совместимость со старым названием


@dataclass
class Listing:
    """Отдельное объявление (из разрешённого фида пользователя)."""
    id: str
    model_key: str
    price: int
    server: str = ""
    url: str = ""
    source: str = "feed"
    available: bool = True
    ts: float = field(default_factory=time.time)
    name: str = ""
    category: str = ""

    @property
    def title(self) -> str:
        return self.name or self.model_key


@dataclass
class ModelStats:
    """Агрегированная статистика рынка по объекту на сервере (публичные данные wiki)."""
    model_key: str
    server: str
    quantity: int
    avg: int
    min: int
    max: int
    source: str = "wiki"
    ts: float = field(default_factory=time.time)
    category: str = ""


@dataclass
class SourceResult:
    listings: list[Listing] = field(default_factory=list)
    stats: list[ModelStats] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
