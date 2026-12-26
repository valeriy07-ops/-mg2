"""Ядро: сканирование, универсальное сопоставление объектов, оценка, оповещения, ограничения.

Режим покупки: автопокупки нет (см. buyer.py). Найденное предложение, прошедшее все проверки,
приходит мгновенным оповещением со ссылкой — покупаете вручную. Действуют: лимит цены, минимальная
скидка, фильтр подозрительных цен, дедупликация, общий и индивидуальный бюджеты, лимит оповещений
за сессию и аварийная остановка.

Данные и сравнения строго по серверу (по умолчанию Orlando) и только между сопоставимыми объектами
(та же категория, тот же объект).
"""
from __future__ import annotations

import asyncio
import logging
import random
import time

from . import analysis
from .analysis import fmt
from .buyer import AutoBuy, check_budgets
from .config import DEFAULT_SERVER
from .db import Database
from .http import BlockedError, HttpError
from .messages import format_deal
from .models import Item, Listing, ModelStats, norm

log = logging.getLogger("sniper.engine")
WIKI_PAGE = "https://wiki.majestic-rp.ru/en/"


class Engine:
    def __init__(self, cfg: dict, db: Database, sources: list, notifier, autobuy: AutoBuy | None = None):
        self.cfg, self.db, self.sources, self.notifier = cfg, db, sources, notifier
        self.autobuy = autobuy or AutoBuy()
        self.paused = False            # True после /stop
        self.session_alerts = 0
        self.cap_notified = False
        self.last_scan_ts: float | None = None
        self.last_errors: list[str] = []
        self._loop_stop = asyncio.Event()

    # ---------- настройки (персистентные) ----------
    @property
    def server(self) -> str:
        """Основной сервер: ручной выбор пользователя, иначе default_server (по умолчанию Orlando)."""
        return self.db.get_setting("server_override") or self.cfg.get("default_server") or DEFAULT_SERVER

    def set_server(self, s: str) -> None:
        s = s.strip()
        if not s:
            raise ValueError("пустое название сервера")
        self.db.set_setting("server_override", s)

    def reset_server(self) -> None:
        self.db.del_setting("server_override")

    @property
    def budget(self) -> int:
        return int(self.db.get_setting("budget", self.cfg["budget"]))

    def set_budget(self, v: int) -> None:
        self.db.set_setting("budget", int(v))

    @property
    def alerts_enabled(self) -> bool:
        return self.db.get_setting("alerts_enabled", str(self.cfg["alerts_enabled"])) == "True"

    def set_alerts(self, on: bool) -> None:
        self.db.set_setting("alerts_enabled", bool(on))

    def remaining_budget(self) -> int | None:
        return None if self.budget <= 0 else max(0, self.budget - self.db.total_spent())

    # ---------- управление ----------
    def emergency_stop(self) -> None:
        self.paused = True
        self.set_alerts(False)
        log.warning("EMERGENCY STOP")

    def resume(self) -> None:
        """/start: снять паузу, включить оповещения, сбросить счётчик сессии."""
        self.paused = False
        self.set_alerts(True)
        self.session_alerts = 0
        self.cap_notified = False

    def request_shutdown(self) -> None:
        self._loop_stop.set()

    def item_server(self, it: Item) -> str:
        return it.server or self.server

    def category_name(self, key: str) -> str:
        for c in self.db.list_categories():
            if c["key"] == key:
                return c["name"]
        return key

    # ---------- один цикл ----------
    async def scan_once(self) -> int:
        """Возвращает число отправленных оповещений."""
        if self.paused:
            return 0
        items = self.db.list_items(only_enabled=True)
        if not items:
            return 0
        sent = 0
        self.last_errors = []
        imap = {i.model_key.lower(): i for i in items}
        for src in self.sources:
            res = await src.fetch(items, self.server)
            self.last_errors += [f"{src.name}: {e}" for e in res.errors]
            for st in res.stats:
                it = imap.get(st.model_key.lower())
                if it:
                    sent += await self._handle_stats(st, it)
            if res.listings:
                sent += await self._handle_listings(res.listings, items)
        self.db.prune_observations(30)
        self.last_scan_ts = time.time()
        return sent

    # ---------- wiki-агрегаты ----------
    async def _handle_stats(self, st: ModelStats, it: Item) -> int:
        if st.server.lower() != self.item_server(it).lower():
            return 0  # данные чужого сервера не используем
        st.category = st.category or it.category
        prev = self.db.last_stats(st.model_key, st.server)
        self.db.add_stats(st)  # история цен
        a = self.cfg["analysis"]
        v = analysis.stats_signal(prev, st, it, st.avg, suspicious_ratio=a["suspicious_ratio"],
                                  min_quantity=a.get("min_stats_quantity", 1))
        if not v.ok:
            log.debug("stats %s: %s", st.model_key, v.reasons)
            return 0
        url = WIKI_PAGE + (it.wiki_slug or "")
        return await self._alert("stat", f"stat:{st.server}:{st.model_key}:{st.min}", st.server, it,
                                 it.title, st.category or it.category, v, url, is_aggregate=True,
                                 extras=[f"В продаже: {st.quantity} шт."])

    # ---------- объявления (любые категории) ----------
    def _match(self, it: Item, li: Listing) -> bool:
        if self.item_server(it).lower() != li.server.lower():
            return False
        if it.category and li.category and norm(it.category) != norm(li.category):
            return False  # разные категории не сравниваем
        if it.is_wildcard:
            return bool(it.category) and norm(it.category) == norm(li.category)
        names = {norm(li.model_key), norm(li.title)}
        return norm(it.model_key) in names or (bool(it.name) and norm(it.name) in names)

    async def _handle_listings(self, listings: list[Listing], items: list[Item]) -> int:
        a = self.cfg["analysis"]
        servers = {self.server.lower()} | {i.server.lower() for i in items if i.server}
        kept: list[Listing] = []
        dropped = 0
        for li in listings:
            if not li.server or li.server.lower() not in servers:
                dropped += 1
                continue
            if li.category:
                self.db.ensure_category(li.category)  # новые категории рынка появляются сами
            kept.append(li)
        if dropped:
            self.last_errors.append(f"feed: пропущено {dropped} объявл. (другой сервер или сервер не указан)")
        # 1) копим наблюдения — основа рыночной статистики
        pre: list[tuple[Listing, Item | None]] = []
        for li in kept:
            matches = [i for i in items if self._match(i, li)]
            matches.sort(key=lambda i: i.is_wildcard)  # точное совпадение важнее «весь рынок»
            it = matches[0] if matches else None
            cat = li.category or (it.category if it else "")
            self.db.observe(li, cat)
            pre.append((li, it))
        # 2) оцениваем
        sent = 0
        snap_done: set[tuple] = set()
        for li, it in pre:
            if not it:
                continue
            cat = li.category or it.category
            sample = self.db.market_sample(cat, li.model_key, li.server, a["history_days"], exclude_id=li.id)
            ms = analysis.market_stats(sample) if len(sample) >= a.get("min_samples", 3) else None
            ref, med, n = (ms.avg, ms.median, ms.n) if ms else (None, None, 0)
            if ref is None and not it.is_wildcard:
                last = self.db.last_stats(it.model_key, li.server)
                if last and last.quantity >= a.get("min_stats_quantity", 1):
                    ref = last.avg  # запасной эталон — агрегаты wiki по тому же объекту и серверу
            v = analysis.evaluate_price(li.price, it, ref, suspicious_ratio=a["suspicious_ratio"],
                                        min_discount_pct=a["min_discount_pct"], available=li.available,
                                        median=med, sample=n)
            sk = (li.server.lower(), norm(cat), norm(li.model_key))
            if sk not in snap_done:
                snap_done.add(sk)
                self.db.add_snapshot(li.server, cat, li.model_key, self.db.market_sample(cat, li.model_key, li.server, a["history_days"]))
            if not v.ok:
                log.info("объявление %s отклонено: %s", li.id, v.reasons)
                continue
            extras = []
            if sample and li.price <= min(sample):
                extras.append(f"💎 Самое дешёвое из {len(sample) + 1} объявлений на рынке")
            sent += await self._alert("listing", f"listing:{li.id}:{li.price}", li.server, it, li.title, cat,
                                      v, li.url, extras=extras)
        return sent

    # ---------- оповещение ----------
    async def _alert(self, kind, key, server, it: Item, title, category, v, url, *, is_aggregate=False,
                     extras=None) -> int:
        if not self.alerts_enabled:
            return 0
        if self.session_alerts >= self.cfg["max_alerts_per_session"]:
            if not self.cap_notified:
                self.cap_notified = True
                await self.notifier.send("⚠️ Достигнут лимит оповещений за сессию. /start сбросит счётчик.")
            return 0
        if not self.db.add_finding(key, kind, server, it.model_key, v.price, v.reference, v.discount_pct,
                                   v.target_hit, url, title, category):
            return 0  # уже обрабатывали — защита от дублей
        self.session_alerts += 1
        extras = list(extras or [])
        for w in check_budgets(self.db, it, v.price, self.remaining_budget()):
            extras.append("⛔ Цена " + w)
        if it.auto_buy and not self.autobuy.supported:
            extras.append("ℹ️ Автопокупка недоступна (" + self.autobuy.reason.split(" — ")[0] + "). Купите вручную.")
        else:
            extras.append(f"После покупки: /bought {it.model_key} {v.price}")
        await self.notifier.send(format_deal(
            category=self.category_name(category), title=title, price=v.price, server=server, url=url,
            average=v.reference, benefit_pct=v.discount_pct, median=v.median, sample=v.sample,
            target_hit=v.target_hit, is_aggregate=is_aggregate, extras=extras))
        return 1

    # ---------- supervisor ----------
    async def run_forever(self) -> None:
        """Цикл с автоматическим восстановлением после сбоев и backoff."""
        fails = 0
        while not self._loop_stop.is_set():
            delay = self.cfg["scan_interval_sec"]
            try:
                await self.scan_once()
                fails = 0
            except BlockedError as e:
                fails += 1
                delay = min(900, 120 * fails)
                log.warning("Доступ ограничен сайтом (%s). Пауза %ss, без обхода защиты.", e, delay)
                await self.notifier.send(f"⚠️ Сайт ограничил доступ ({e}). Пауза {delay} сек.")
            except HttpError as e:
                fails += 1
                delay = min(300, self.cfg["scan_interval_sec"] * 2 ** min(fails, 4)) + random.uniform(0, 3)
                log.warning("Сетевая ошибка: %s (повтор через %.0fs)", e, delay)
            except Exception:  # любой сбой не должен убивать процесс
                fails += 1
                delay = min(300, 10 * fails)
                log.exception("Сбой цикла сканирования")
            try:
                await asyncio.wait_for(self._loop_stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    def status_text(self) -> str:
        left = self.remaining_budget()
        items = self.db.list_items()
        on = sum(1 for i in items if i.enabled)
        cats = sorted({i.category for i in items if i.category})
        return "\n".join([
            f"Сканер: {'⏸ остановлен (/start)' if self.paused else '▶️ работает'}",
            f"Оповещения: {'вкл' if self.alerts_enabled else 'выкл'}",
            f"Сервер: {self.server}" + (" (по умолчанию)" if not self.db.get_setting("server_override") else " (выбран вручную)"),
            f"Бюджет: {'без лимита' if left is None else fmt(self.budget) + ' (остаток ' + fmt(left) + ')'}",
            f"Оповещений за сессию: {self.session_alerts}/{self.cfg['max_alerts_per_session']}",
            f"Позиций: {len(items)} (активных {on}), категорий: {len(cats)}",
            f"Автопокупка: {'доступна' if self.autobuy.supported else 'недоступна — только оповещения'}",
            f"Ошибки последнего скана: {len(self.last_errors)}",
        ])
