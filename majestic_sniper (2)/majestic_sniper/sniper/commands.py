"""Обработчик команд Telegram (чистая функция — легко тестировать)."""
from __future__ import annotations

import shlex
import time

from .analysis import fmt, parse_price
from .engine import Engine
from .items import ItemService, parse_opts

HELP = """Команды:
/start — запуск/возобновление
/status — состояние
/items — мои отслеживания (/models — то же)
/add <ссылка wiki|ключ|название> <лимит> [цель] [cat=house disc=20 min=1m budget=5m server=Orlando name="..."]
/remove <ключ> · /enable <ключ> · /disable <ключ>
/setmax <ключ> <цена> · /set <ключ> параметр=значение ...
/categories · /addcategory <ключ> [название]
/prices <ключ> — история цен
/server [название|reset] — сервер (по умолчанию Orlando)
/budget <сумма|0> — общий бюджет
/autobuy_on, /autobuy_off — оповещения вкл/выкл (покупки — вручную)
/bought <ключ> <цена> — записать вашу покупку
/history — покупки и находки
/stop — экстренная остановка"""


def _ts(t: float) -> str:
    return time.strftime("%d.%m %H:%M", time.localtime(t))


def handle_command(engine: Engine, text: str) -> str:
    try:
        parts = shlex.split(text.strip())
    except ValueError:
        parts = text.strip().split()
    if not parts:
        return ""
    cmd = parts[0].split("@")[0].lower()
    args = parts[1:]
    db = engine.db
    svc = ItemService(db)
    try:
        if cmd == "/start":
            engine.resume()
            return f"▶️ Запущено. Сервер: {engine.server}. Оповещения включены.\n" + HELP
        if cmd == "/status":
            return engine.status_text()
        if cmd in ("/items", "/models"):
            its = db.list_items()
            if not its:
                return "Список пуст. Пример: /add car/m7g70 5m 4m"
            rows = []
            for i in its:
                srv = i.server or engine.server
                st = db.last_stats(i.model_key, srv)
                cur = f" | мин {fmt(st.min)}, ср. {fmt(st.avg)}" if st else ""
                rows.append(f"{'🟢' if i.enabled else '⚪'} [{i.category or '—'}] {i.title} ({i.model_key}) · {srv}: "
                            f"лимит {fmt(i.max_price)}, цель {fmt(i.target_price or None)}"
                            + (f", скидка ≥{i.min_discount_pct:g}%" if i.min_discount_pct else "") + cur)
            return "\n".join(rows)
        if cmd == "/add":
            if len(args) < 2:
                return "Формат: /add <ссылка wiki|ключ|название> <лимит> [цель] [параметры]"
            pos = [a for a in args[1:] if "=" not in a]
            opts = parse_opts([a for a in args[1:] if "=" in a])
            it = svc.add(args[0], pos[0] if pos else None, pos[1] if len(pos) > 1 else None, **opts)
            return (f"✅ {it.title} ({it.model_key}) · категория {it.category or '—'}: лимит {fmt(it.max_price)}, "
                    f"цель {fmt(it.target_price or None)}")
        if cmd == "/remove":
            return ("🗑 Удалено" if args and svc.remove(args[0]) else "Такой позиции нет")
        if cmd in ("/enable", "/disable"):
            if not args:
                return f"Формат: {cmd} <ключ>"
            svc.set_enabled(args[0], cmd == "/enable")
            return "🟢 Мониторинг включён" if cmd == "/enable" else "⚪ Мониторинг выключен"
        if cmd == "/setmax":
            if len(args) < 2:
                return "Формат: /setmax <ключ> <цена>"
            it = svc.update(args[0], max_price=args[1])
            return f"Лимит {it.model_key}: {fmt(it.max_price)}"
        if cmd == "/set":
            if len(args) < 2:
                return "Формат: /set <ключ> параметр=значение ..."
            it = svc.update(args[0], **parse_opts(args[1:]))
            return f"Обновлено: {it.title} — лимит {fmt(it.max_price)}, цель {fmt(it.target_price or None)}, " \
                   f"категория {it.category or '—'}, сервер {it.server or engine.server}"
        if cmd == "/categories":
            rows = []
            for c in db.list_categories():
                n = len(db.list_items(category=c["key"]))
                rows.append(f"• {c['key']} — {c['name']}" + (f" ({n} поз.)" if n else "") + (" · авто" if c["auto"] else ""))
            return "\n".join(rows)
        if cmd == "/addcategory":
            if not args:
                return "Формат: /addcategory <ключ> [название]"
            db.add_category(args[0], " ".join(args[1:]) or args[0])
            return f"Категория «{args[0]}» добавлена"
        if cmd == "/prices":
            if not args:
                return "Формат: /prices <ключ>"
            it = db.get_item(args[0])
            srv = (it.server if it and it.server else engine.server)
            rows = db.price_history(it.model_key if it else args[0], srv, 15)
            if not rows:
                return f"История цен пуста (сервер {srv})"
            return f"История цен · {srv}\n" + "\n".join(
                f"{_ts(r['ts'])} [{r['source']}] мин {fmt(r['min'])}, ср. {fmt(r['avg'])}"
                + (f", мед. {fmt(r['median'])}" if r["median"] else "") + f", n={r['n']}" for r in rows)
        if cmd == "/server":
            if not args:
                return f"Сервер: {engine.server}"
            if args[0].lower() == "reset":
                engine.reset_server()
                return f"Сервер сброшен на значение по умолчанию: {engine.server}"
            engine.set_server(" ".join(args))
            return f"Сервер: {engine.server}"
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
                out.append(f"• {_ts(p['ts'])} {p['model_key']} {fmt(p['price'])}")
            if len(out) == 1:
                out.append("—")
            out.append("Последние находки:")
            for f in db.list_findings(10):
                out.append(f"• {_ts(f['ts'])} [{f.get('category') or '—'}] {f['model_key']} {fmt(f['price'])}"
                           + (f" (−{f['discount_pct']:g}%)" if f.get("discount_pct") else ""))
            return "\n".join(out)
        if cmd == "/stop":
            engine.emergency_stop()
            return "🛑 Остановлено: сканер на паузе, оповещения выключены. /start — возобновить."
        return "Неизвестная команда.\n" + HELP
    except ValueError as e:
        return f"Ошибка: {e}"
