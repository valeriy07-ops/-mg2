"""Панель управления на tkinter (входит в стандартный Python для Windows, без доп. пакетов)."""
from __future__ import annotations

import asyncio
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from .analysis import fmt, parse_price
from .app import run_all
from .models import Watch

SERVERS = ["New York", "Detroit", "Chicago", "San Francisco", "Atlanta", "San Diego", "Los Angeles",
           "Miami", "Las Vegas", "Washington", "Dallas", "Boston", "Houston", "Seattle", "Phoenix",
           "Denver", "Portland", "Berlin", "Warsaw"]


def run_gui(cfg, db, engine, bot) -> None:
    loop = asyncio.new_event_loop()
    threading.Thread(target=lambda: loop.run_until_complete(run_all(engine, bot)), daemon=True).start()

    root = tk.Tk()
    root.title("Majestic Market Watcher")
    root.geometry("980x620")

    top = ttk.Frame(root, padding=6)
    top.pack(fill="x")
    status = tk.StringVar()
    ttk.Label(top, textvariable=status).pack(side="left")

    def start():
        engine.paused = False

    def stop():
        engine.paused = True

    ttk.Button(top, text="▶ Запуск сканера", command=start).pack(side="left", padx=4)
    ttk.Button(top, text="⏸ Стоп сканера", command=stop).pack(side="left")
    alerts_var = tk.BooleanVar(value=engine.alerts_enabled)
    ttk.Checkbutton(top, text="Оповещения (Auto-Buy = только оповещение)", variable=alerts_var,
                    command=lambda: engine.set_alerts(alerts_var.get())).pack(side="left", padx=10)
    ttk.Button(top, text="🛑 СТОП ВСЁ", command=lambda: (engine.emergency_stop(), alerts_var.set(False))).pack(side="right")

    srv = ttk.Combobox(top, values=SERVERS, width=16, state="normal")
    srv.set(engine.server)
    srv.pack(side="right", padx=6)
    srv.bind("<<ComboboxSelected>>", lambda e: engine.set_server(srv.get()))
    srv.bind("<Return>", lambda e: engine.set_server(srv.get()))
    ttk.Label(top, text="Сервер:").pack(side="right")

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=6, pady=6)

    def table(parent, cols, widths):
        t = ttk.Treeview(parent, columns=cols, show="headings")
        for c, w in zip(cols, widths):
            t.heading(c, text=c)
            t.column(c, width=w, anchor="w")
        t.pack(fill="both", expand=True)
        return t

    f_models = ttk.Frame(nb)
    nb.add(f_models, text="Модели")
    models_t = table(f_models, ("Модель", "Лимит", "Цель", "Мин. сейчас", "Средняя", "В продаже"),
                     (200, 120, 120, 130, 130, 100))
    form = ttk.Frame(f_models, padding=4)
    form.pack(fill="x")
    e_key, e_max, e_tgt = ttk.Entry(form, width=22), ttk.Entry(form, width=12), ttk.Entry(form, width=12)
    for lbl, e in (("Ключ (car/m7g70):", e_key), ("Лимит:", e_max), ("Цель:", e_tgt)):
        ttk.Label(form, text=lbl).pack(side="left")
        e.pack(side="left", padx=4)

    def add():
        try:
            mx = parse_price(e_max.get())
            tg = parse_price(e_tgt.get()) if e_tgt.get().strip() else 0
            if not e_key.get().strip() or (tg and tg > mx):
                raise ValueError("проверьте ключ и цены (цель ≤ лимита)")
            db.upsert_watch(Watch(e_key.get().strip(), mx, tg))
        except ValueError as ex:
            messagebox.showerror("Ошибка", str(ex))

    def remove():
        for iid in models_t.selection():
            db.remove_watch(iid)

    ttk.Button(form, text="Добавить/обновить", command=add).pack(side="left", padx=6)
    ttk.Button(form, text="Удалить выбранную", command=remove).pack(side="left")

    f_find = ttk.Frame(nb)
    nb.add(f_find, text="Найденные объявления")
    find_t = table(f_find, ("Время", "Модель", "Сервер", "Цена", "Эталон", "Скидка %", "Цель", "Ссылка"),
                   (110, 160, 110, 110, 110, 80, 60, 250))
    find_t.bind("<Double-1>", lambda e: (lambda v: v and v[-1].startswith("http") and webbrowser.open(v[-1]))(
        find_t.item(find_t.focus(), "values")))

    f_buy = ttk.Frame(nb)
    nb.add(f_buy, text="История покупок")
    buy_t = table(f_buy, ("Время", "Модель", "Цена"), (160, 260, 140))
    bf = ttk.Frame(f_buy, padding=4)
    bf.pack(fill="x")
    b_key, b_price = ttk.Entry(bf, width=22), ttk.Entry(bf, width=14)
    ttk.Label(bf, text="Купил:").pack(side="left")
    b_key.pack(side="left", padx=4)
    b_price.pack(side="left", padx=4)

    def bought():
        try:
            db.add_purchase(b_key.get().strip(), parse_price(b_price.get()))
        except ValueError as ex:
            messagebox.showerror("Ошибка", str(ex))

    ttk.Button(bf, text="Записать покупку", command=bought).pack(side="left")

    def refresh():
        left = engine.remaining_budget()
        status.set(f"{'⏸ пауза' if engine.paused else '▶ работает'} · бюджет: "
                   f"{'∞' if left is None else fmt(left)} · оповещений: {engine.session_alerts}")
        models_t.delete(*models_t.get_children())
        for w in db.list_watches():
            st = db.last_stats(w.model_key, engine.server)
            models_t.insert("", "end", iid=w.model_key, values=(
                w.model_key, fmt(w.max_price), fmt(w.target_price or None),
                fmt(st.min) if st else "—", fmt(st.avg) if st else "—", st.quantity if st else "—"))
        find_t.delete(*find_t.get_children())
        for f in db.list_findings(100):
            find_t.insert("", "end", values=(
                time.strftime("%d.%m %H:%M", time.localtime(f["ts"])), f["model_key"], f["server"],
                fmt(f["price"]), fmt(f["reference"]), f["discount_pct"], "🎯" if f["target_hit"] else "",
                f["url"]))
        buy_t.delete(*buy_t.get_children())
        for p in db.list_purchases(100):
            buy_t.insert("", "end", values=(time.strftime("%d.%m %H:%M", time.localtime(p["ts"])),
                                            p["model_key"], fmt(p["price"])))
        root.after(3000, refresh)

    refresh()
    root.protocol("WM_DELETE_WINDOW", lambda: (engine.request_shutdown(), root.destroy()))
    root.mainloop()
