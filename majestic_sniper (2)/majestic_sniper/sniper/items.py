"""Сервис управления отслеживаемыми объектами (Items). Общий для Telegram, окна и тестов:
вся валидация — здесь, интерфейсы остаются тонкими."""
from __future__ import annotations

import dataclasses
import re
from urllib.parse import urlparse

from .analysis import parse_price
from .db import Database
from .models import Item

_LANGS = {"en", "ru", "pl", "de", "es", "fr", "pt", "tr", "uk"}

FIELD_ALIASES = {
    "name": "name", "название": "name",
    "cat": "category", "category": "category", "категория": "category",
    "server": "server", "сервер": "server",
    "max": "max_price", "лимит": "max_price",
    "target": "target_price", "цель": "target_price",
    "disc": "min_discount_pct", "discount": "min_discount_pct", "скидка": "min_discount_pct",
    "min": "min_price", "мин": "min_price",
    "budget": "budget", "бюджет": "budget",
    "ref": "source_ref", "wiki": "source_ref",
    "enabled": "enabled", "вкл": "enabled",
    "auto": "auto_buy",
}
PRICE_FIELDS = {"max_price", "target_price", "min_price", "budget"}


def parse_ref(text: str) -> tuple[str, str, str]:
    """Возвращает (ключ, категория, source_ref).
    URL wiki  https://wiki.majestic-rp.ru/en/vehicles/car/m7g70 -> ('car/m7g70','car','vehicles/car/m7g70')
    'car/m7g70' (формат версии 1)                                -> ('car/m7g70','car','vehicles/car/m7g70')
    'Дом на холме' / '*'                                         -> (как есть, '', '')"""
    t = text.strip()
    if re.match(r"https?://", t, re.I):
        parts = [p for p in urlparse(t).path.split("/") if p]
        if parts and parts[0].lower() in _LANGS:
            parts = parts[1:]
        if len(parts) < 2:
            raise ValueError("в ссылке не найден путь к странице объекта")
        return "/".join(parts[-2:]), parts[-2], "/".join(parts)
    if "/" in t and " " not in t:
        parts = [p for p in t.split("/") if p]
        if len(parts) == 2:
            return t, parts[0], "vehicles/" + t
        if len(parts) >= 3:
            return "/".join(parts[-2:]), parts[-2], "/".join(parts)
    return t, "", ""


def _coerce(field: str, value):
    if field in PRICE_FIELDS:
        v = parse_price(value) if not isinstance(value, int) else value
        if v < 0:
            raise ValueError("цена не может быть отрицательной")
        return v
    if field == "min_discount_pct":
        v = float(str(value).replace("%", "").replace(",", "."))
        if not 0 <= v < 100:
            raise ValueError("скидка должна быть от 0 до 99%")
        return v
    if field in ("enabled", "auto_buy"):
        if isinstance(value, bool):
            return value
        s = str(value).strip().lower()
        if s in ("1", "true", "yes", "on", "да", "вкл"):
            return True
        if s in ("0", "false", "no", "off", "нет", "выкл"):
            return False
        raise ValueError(f"не понял значение «{value}» для {field}")
    return str(value).strip()


def parse_opts(tokens: list[str]) -> dict:
    """['cat=house', 'disc=20%', 'name=Дом'] -> {'category':'house','min_discount_pct':20.0,...}.
    Значения с пробелами берутся в кавычки: name="Дом на холме"."""
    out: dict = {}
    for tok in tokens:
        if "=" not in tok:
            raise ValueError(f"параметр «{tok}» должен быть в виде имя=значение")
        k, v = tok.split("=", 1)
        f = FIELD_ALIASES.get(k.strip().lower())
        if not f:
            raise ValueError(f"неизвестный параметр «{k}». Доступны: " + ", ".join(sorted(set(FIELD_ALIASES))))
        out[f] = _coerce(f, v.strip().strip('"\''))
    return out


class ItemService:
    def __init__(self, db: Database):
        self.db = db

    def add(self, ref_or_name: str, max_price=None, target_price=None, **fields) -> Item:
        key, cat, ref = parse_ref(ref_or_name)
        if not key:
            raise ValueError("пустое название/ключ")
        old = self.db.get_item(key)
        if old:  # повторное «добавить» = обновление: не теряем уже заданные ссылку/категорию
            key, cat, ref = old.model_key, cat or old.category, ref or old.source_ref
        item = Item(key, 0, category=cat, source_ref=ref)
        for k, v in fields.items():
            if k not in {f.name for f in dataclasses.fields(Item)}:
                raise ValueError(f"неизвестное поле {k}")
            setattr(item, k, _coerce(k, v) if k != "model_key" else v)
        if max_price not in (None, ""):
            item.max_price = _coerce("max_price", max_price)
        if target_price not in (None, ""):
            item.target_price = _coerce("target_price", target_price)
        self._validate(item)
        self.db.upsert_item(item)
        return item

    def update(self, key: str, **fields) -> Item:
        item = self.db.get_item(key)
        if not item:
            raise ValueError(f"объект «{key}» не найден")
        for k, v in fields.items():
            if k in ("model_key",) or k not in {f.name for f in dataclasses.fields(Item)}:
                raise ValueError(f"нельзя изменить поле {k}")
            setattr(item, k, _coerce(k, v))
        self._validate(item)
        self.db.upsert_item(item)
        return item

    def set_enabled(self, key: str, on: bool) -> Item:
        return self.update(key, enabled=on)

    def remove(self, key: str) -> bool:
        it = self.db.get_item(key)
        return bool(it) and self.db.remove_item(it.model_key)

    @staticmethod
    def _validate(it: Item) -> None:
        if it.max_price <= 0 and it.min_discount_pct <= 0:
            raise ValueError("задайте максимальную цену (или минимальную скидку)")
        if it.target_price and it.max_price and it.target_price > it.max_price:
            raise ValueError("желаемая цена не может быть выше максимальной")
        if it.min_price and it.max_price and it.min_price > it.max_price:
            raise ValueError("минимальная цена не может быть выше максимальной")
        if it.is_wildcard and not it.category:
            raise ValueError("для '*' (весь рынок категории) укажите категорию: cat=house")
