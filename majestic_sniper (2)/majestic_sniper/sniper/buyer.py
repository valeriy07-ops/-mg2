"""Auto-Buy как отдельный модуль + проверки бюджета (общий и по позиции).

ВАЖНО: у Majestic RP Market не найдено официального и технически поддерживаемого механизма покупки
(нет документированного API; покупка происходит внутри игры). Поэтому AutoBuy.supported == False,
а фактический режим работы — быстрое оповещение со ссылкой для РУЧНОЙ покупки (AssistBuyer).
Если такой механизм появится, достаточно реализовать AutoBuy.attempt() и выставить supported=True;
движок уже вызывает его для позиций с auto_buy=True и применяет те же проверки.
"""
from __future__ import annotations

from dataclasses import dataclass

from .db import Database
from .models import Item


@dataclass
class BuyResult:
    performed: bool
    status: str          # 'not_supported' | 'success' | 'failed'
    message: str = ""


class AutoBuy:
    supported = False
    reason = ("официального механизма покупки у Majestic RP Market не найдено — "
              "автоматические покупки отключены, используйте ручную покупку по оповещению")

    def attempt(self, item: Item, price: int, url: str) -> BuyResult:
        return BuyResult(False, "not_supported", self.reason)


def check_budgets(db: Database, item: Item, price: int, global_left: int | None) -> list[str]:
    """Предупреждения о бюджете (пустой список — всё в порядке)."""
    out = []
    if global_left is not None and price > global_left:
        out.append(f"превышает остаток общего бюджета ({global_left:,})".replace(",", " "))
    if item.budget:
        left = max(0, item.budget - db.item_spent(item.model_key))
        if price > left:
            out.append(f"превышает остаток бюджета позиции ({left:,})".replace(",", " "))
    return out
