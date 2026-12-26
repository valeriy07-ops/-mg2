"""Простые структуры данных."""
from __future__ import annotations

from dataclasses import dataclass, field
import time


@dataclass
class Watch:
    """Отслеживаемая модель. model_key: 'car/m7g70' (slug на wiki) или любое имя из фида."""
    model_key: str
    max_price: int
    target_price: int = 0
    enabled: bool = True
    name: str = ""

    @property
    def wiki_slug(self) -> str | None:
        return self.model_key if "/" in self.model_key else None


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


@dataclass
class ModelStats:
    """Агрегированная статистика рынка по модели на сервере (публичные данные wiki)."""
    model_key: str
    server: str
    quantity: int
    avg: int
    min: int
    max: int
    source: str = "wiki"
    ts: float = field(default_factory=time.time)


@dataclass
class SourceResult:
    listings: list[Listing] = field(default_factory=list)
    stats: list[ModelStats] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
