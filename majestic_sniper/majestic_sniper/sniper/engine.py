"""Ядро: сканирование, оценка, оповещения, ограничения и «аварийный выключатель».

Покупки НЕ совершаются: у Majestic RP Market не найдено официального механизма покупки,
а покупка происходит внутри игры. Модуль «Auto-Buy» из ТЗ реализован как Assist-режим:
как только находка проходит все проверки, приходит мгновенное оповещение со ссылкой/путём,
а покупку вы делаете вручную. Здесь же работают бюджет, лимит оповещений за сессию,
дедупликация и kill-switch (флаг alerts_enabled и /stop).
"""
from __future__ import annotations

import asyncio
import logging
import random
import time

from . import analysis
from .analysis import fmt
from .db import Database
from .http import BlockedError, HttpError
from .models import Listing, ModelStats, Watch

log = logging.getLogger("sniper.engine")
WIKI_PAGE = "https://wiki.majestic-rp.ru/en/vehicles/"


class Engine:
    def __init__(self, cfg: dict, db: Database, sources: list, notifier):
        self.cfg, self.db, self.sources, self.notifier = cfg, db, sources, notifier
        self.paused = False            # True после /stop
        self.session_alerts = 0
        self.cap_notified = False
        self.last_scan_ts: float | None = None
        self.last_errors: list[str] = []
        self.blocked_until = 0.0
        self._loop_stop = asyncio.Event()

    # ---------- настройки (персистентные) ----------
    @property
    def server(self) -> str:
        return self.db.get_setting("server", self.cfg["server"])

    def set_server(self, s: str) -> None:
        self.db.set_setting("server", s)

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

    # ---------- один цикл ----------
    async def scan_once(self) -> int:
        """Возвращает число отправленных оповещений."""
        if self.paused:
            return 0
        watches = self.db.list_watches(only_enabled=True)
        if not watches:
            return 0
        sent = 0
        self.last_errors = []
        for src in self.sources:
            res = await src.fetch(watches, self.server)
            self.last_errors += [f"{src.name}: {e}" for e in res.errors]
            wmap = {w.model_key.lower(): w for w in watches}
            for st in res.stats:
                w = wmap.get(st.model_key.lower())
                if w:
                    sent += await self._handle_stats(st, w)
            for li in res.listings:
                w = wmap.get(li.model_key.lower())
                if w:
                    sent += await self._handle_listing(li, w)
        self.last_scan_ts = time.time()
        return sent

    def _reference(self, model_key: str, server: str) -> int | None:
        hist = self.db.stats_since(model_key, server, self.cfg["analysis"]["history_days"])
        return analysis.reference_price(hist, self.db.last_stats(model_key, server))

    async def _handle_stats(self, st: ModelStats, w: Watch) -> int:
        prev = self.db.last_stats(st.model_key, st.server)
        self.db.add_stats(st)  # история цен
        a = self.cfg["analysis"]
        v = analysis.stats_signal(prev, st, w, st.avg, suspicious_ratio=a["suspicious_ratio"])
        if not v.ok:
            log.debug("stats %s: %s", st.model_key, v.reasons)
            return 0
        url = WIKI_PAGE + st.model_key
        return await self._alert("stat", f"stat:{st.server}:{st.model_key}:{st.min}", st.server,
                                 st.model_key, v, url,
                                 note=f"минимум на сервере (в продаже {st.quantity} шт., средняя {fmt(st.avg)})")

    async def _handle_listing(self, li: Listing, w: Watch) -> int:
        a = self.cfg["analysis"]
        ref = self._reference(li.model_key, li.server or self.server)
        v = analysis.evaluate_price(li.price, w, ref, suspicious_ratio=a["suspicious_ratio"],
                                    min_discount_pct=a["min_discount_pct"], available=li.available)
        if not v.ok:
            log.info("listing %s отклонён: %s", li.id, v.reasons)
            return 0
        return await self._alert("listing", f"listing:{li.id}:{li.price}", li.server or self.server,
                                 li.model_key, v, li.url, note=f"объявление #{li.id}")

    async def _alert(self, kind, key, server, model_key, v, url, note="") -> int:
        if not self.alerts_enabled:
            return 0
        if self.session_alerts >= self.cfg["max_alerts_per_session"]:
            if not self.cap_notified:
                self.cap_notified = True
                await self.notifier.send("⚠️ Достигнут лимит оповещений за сессию. /start сбросит счётчик.")
            return 0
        if not self.db.add_finding(key, kind, server, model_key, v.price, v.reference, v.discount_pct,
                                   v.target_hit, url, note):
            return 0  # уже обрабатывали — защита от дублей
        left = self.remaining_budget()
        over = left is not None and v.price > left
        self.session_alerts += 1
        lines = [("🎯 ЦЕЛЬ ДОСТИГНУТА" if v.target_hit else "🔔 Выгодное предложение"),
                 f"{model_key} · {server}", f"Цена: {fmt(v.price)}"]
        if v.reference:
            lines.append(f"Рынок (средняя): {fmt(v.reference)} · скидка {v.discount_pct}%")
        if note:
            lines.append(note)
        if over:
            lines.append(f"⛔ Превышает остаток бюджета ({fmt(left)})")
        lines.append(url or "Откройте маркет в игре и купите вручную")
        lines.append("Покупка — только вручную. После покупки: /bought " + model_key + " " + str(v.price))
        await self.notifier.send("\n".join(lines))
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
        return "\n".join([
            f"Сканер: {'⏸ остановлен (/start)' if self.paused else '▶️ работает'}",
            f"Оповещения: {'вкл' if self.alerts_enabled else 'выкл'}",
            f"Сервер: {self.server}",
            f"Бюджет: {'без лимита' if left is None else fmt(self.budget) + ' (остаток ' + fmt(left) + ')'}",
            f"Оповещений за сессию: {self.session_alerts}/{self.cfg['max_alerts_per_session']}",
            f"Моделей: {len(self.db.list_watches())}",
            f"Ошибки последнего скана: {len(self.last_errors)}",
        ])
