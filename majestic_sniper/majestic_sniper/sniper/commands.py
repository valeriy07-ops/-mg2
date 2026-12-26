"""Обработчик команд Telegram (чистая функция — легко тестировать)."""
from __future__ import annotations

import time

from .analysis import fmt, parse_price
from .engine import Engine
from .models import Watch

HELP = """Команды:
/start — запуск/возобновление
/status — состояние
/models — отслеживаемые модели
/add <ключ> <макс.цена> [цель] — добавить (ключ: car/m7g70)
/remove <ключ> — удалить
/budget <сумма|0> — бюджет (0 = без лимита)
/autobuy_on, /autobuy_off — включить/выключить оповещения (покупки вручную)
/bought <ключ> <цена> — записать вашу покупку
/history — история покупок и находок
/stop — экстренная остановка"""


def handle_command(engine: Engine, text: str) -> str:
    parts = text.strip().split()
    if not parts:
        return ""
    cmd = parts[0].split("@")[0].lower()
    args = parts[1:]
    db = engine.db
    try:
        if cmd == "/start":
            engine.resume()
            return "▶️ Запущено. Оповещения включены.\n" + HELP
        if cmd == "/status":
            return engine.status_text()
        if cmd == "/models":
            ws = db.list_watches()
            if not ws:
                return "Список пуст. /add car/m7g70 5m 4m"
            rows = []
            for w in ws:
                st = db.last_stats(w.model_key, engine.server)
                cur = f" | сейчас мин {fmt(st.min)}, ср. {fmt(st.avg)}" if st else ""
                rows.append(f"• {w.model_key}: лимит {fmt(w.max_price)}, цель {fmt(w.target_price or None)}{cur}")
            return "\n".join(rows)
        if cmd == "/add":
            if len(args) < 2:
                return "Формат: /add <ключ> <макс.цена> [цель]"
            mx = parse_price(args[1])
            tg = parse_price(args[2]) if len(args) > 2 else 0
            if tg and tg > mx:
                return "Цель не может быть выше максимальной цены."
            db.upsert_watch(Watch(args[0], mx, tg))
            return f"✅ {args[0]}: лимит {fmt(mx)}, цель {fmt(tg or None)}"
        if cmd == "/remove":
            if not args:
                return "Формат: /remove <ключ>"
            return "🗑 Удалено" if db.remove_watch(args[0]) else "Такой модели нет"
        if cmd == "/budget":
            if not args:
                return f"Бюджет: {fmt(engine.budget) if engine.budget else 'без лимита'}"
            engine.set_budget(parse_price(args[0]))
            return f"Бюджет: {fmt(engine.budget) if engine.budget else 'без лимита'}"
        if cmd == "/autobuy_on":
            engine.set_alerts(True)
            return ("Оповещения включены. Автоматических покупок нет: официального механизма "
                    "покупки у площадки не найдено — покупайте вручную.")
        if cmd == "/autobuy_off":
            engine.set_alerts(False)
            return "Оповещения выключены."
        if cmd == "/bought":
            if len(args) < 2:
                return "Формат: /bought <ключ> <цена>"
            price = parse_price(args[1])
            db.add_purchase(args[0], price)
            left = engine.remaining_budget()
            return f"Записано: {args[0]} за {fmt(price)}." + ("" if left is None else f" Остаток бюджета {fmt(left)}")
        if cmd == "/history":
            out = ["Покупки:"]
            for p in db.list_purchases(10):
                out.append(f"• {time.strftime('%d.%m %H:%M', time.localtime(p['ts']))} {p['model_key']} {fmt(p['price'])}")
            if len(out) == 1:
                out.append("—")
            out.append("Последние находки:")
            for f in db.list_findings(10):
                out.append(f"• {time.strftime('%d.%m %H:%M', time.localtime(f['ts']))} {f['model_key']} {fmt(f['price'])}")
            return "\n".join(out)
        if cmd == "/stop":
            engine.emergency_stop()
            return "🛑 Остановлено: сканер на паузе, оповещения выключены. /start — возобновить."
        return "Неизвестная команда.\n" + HELP
    except ValueError as e:
        return f"Ошибка: {e}"
