"""Панель управления на tkinter (входит в стандартный Python для Windows, без доп. пакетов).

Вся логика (валидация, сохранение) — в ItemService/Engine; окно только показывает данные и вызывает их.
"""
from __future__ import annotations

import asyncio
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk

from .analysis import fmt, parse_price
from .app import run_all
from .config import DEFAULT_SERVER
from .items import ItemService

# Подсказки для выбора сервера (список можно дополнять вручную в поле ввода).
SERVERS = ["Orlando", "New York", "Detroit", "Chicago", "San Francisco", "Atlanta", "San Diego", "Los Angeles",
           "Miami", "Las Vegas", "Washington", "Dallas", "Boston", "Houston", "Seattle", "Phoenix", "Denver",
           "Portland", "Memphis", "Berlin", "Warsaw"]
SORTS = {"По выгодности": "benefit", "По цене (дешевле сверху)": "price", "По времени": "time"}


def _ts(t: float) -> str:
    return time.strftime("%d.%m %H:%M", time.localtime(t))


def run_gui(cfg, db, engine, bot) -> None:
    loop = asyncio.new_event_loop()
    threading.Thread(target=lambda: loop.run_until_complete(run_all(engine, bot)), daemon=True).start()
    svc = ItemService(db)

    root = tk.Tk()
    root.title("Majestic Market Watcher")
    root.geometry("1180x700")

    # ---------- верхняя панель ----------
    top = ttk.Frame(root, padding=6)
    top.pack(fill="x")
    status = tk.StringVar()
    ttk.Label(top, textvariable=status).pack(side="left")
    ttk.Button(top, text="▶ Запуск сканера", command=lambda: setattr(engine, "paused", False)).pack(side="left", padx=4)
    ttk.Button(top, text="⏸ Стоп сканера", command=lambda: setattr(engine, "paused", True)).pack(side="left")
    alerts_var = tk.BooleanVar(value=engine.alerts_enabled)
    ttk.Checkbutton(top, text="Оповещения (Auto-Buy = оповещение, покупка вручную)", variable=alerts_var,
                    command=lambda: engine.set_alerts(alerts_var.get())).pack(side="left", padx=10)
    ttk.Button(top, text="🛑 СТОП ВСЁ",
               command=lambda: (engine.emergency_stop(), alerts_var.set(False))).pack(side="right")

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=6, pady=6)

    def table(parent, cols, widths, height=None):
        t = ttk.Treeview(parent, columns=cols, show="headings", **({"height": height} if height else {}))
        for c, w in zip(cols, widths):
            t.heading(c, text=c)
            t.column(c, width=w, anchor="w")
        return t

    # ---------- «Мои отслеживания» ----------
    f_my = ttk.Frame(nb)
    nb.add(f_my, text="Мои отслеживания")
    cols = ("Ключ", "Название", "Категория", "Сервер", "Лимит", "Цель", "Скидка %", "Мин.", "Бюджет",
            "Мин. сейчас", "Средняя", "Вкл")
    my_t = table(f_my, cols, (150, 150, 90, 90, 100, 100, 70, 90, 90, 100, 100, 40), height=10)
    my_t.pack(fill="both", expand=True)

    form = ttk.LabelFrame(f_my, text="Позиция (выберите строку для редактирования)", padding=6)
    form.pack(fill="x", pady=4)
    fields: dict[str, tk.Variable] = {}

    def add_field(row, col, label, name, width=18, values=None):
        ttk.Label(form, text=label).grid(row=row, column=col * 2, sticky="e", padx=2, pady=2)
        var = tk.StringVar()
        w = (ttk.Combobox(form, textvariable=var, values=values, width=width - 2) if values
             else ttk.Entry(form, textvariable=var, width=width))
        w.grid(row=row, column=col * 2 + 1, sticky="w", padx=2, pady=2)
        fields[name] = var
        return w

    add_field(0, 0, "Ссылка wiki / ключ / название:", "key", 34)
    add_field(0, 1, "Название:", "name", 20)
    cat_box = add_field(0, 2, "Категория:", "category", 18, values=[c["key"] for c in db.list_categories()])
    add_field(1, 0, "Макс. цена покупки:", "max_price", 18)
    add_field(1, 1, "Желаемая цена:", "target_price", 18)
    add_field(1, 2, "Мин. скидка %:", "min_discount_pct", 10)
    add_field(2, 0, "Мин. цена (ниже — исключать):", "min_price", 18)
    add_field(2, 1, "Бюджет позиции:", "budget", 18)
    add_field(2, 2, "Сервер (пусто = общий):", "server", 14)
    enabled_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(form, text="Мониторинг включён", variable=enabled_var).grid(row=3, column=0, sticky="w")
    auto_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(form, text="Автопокупка (сейчас недоступна — будет оповещение)", variable=auto_var
                    ).grid(row=3, column=1, columnspan=2, sticky="w")

    def selected_key():
        sel = my_t.selection()
        return sel[0] if sel else None

    def load_form(_e=None):
        k = selected_key()
        it = db.get_item(k) if k else None
        if not it:
            return
        vals = {"key": it.model_key, "name": it.name, "category": it.category,
                "max_price": str(it.max_price or ""), "target_price": str(it.target_price or ""),
                "min_discount_pct": f"{it.min_discount_pct:g}" if it.min_discount_pct else "",
                "min_price": str(it.min_price or ""), "budget": str(it.budget or ""), "server": it.server}
        for n, v in vals.items():
            fields[n].set(v)
        enabled_var.set(it.enabled)
        auto_var.set(it.auto_buy)

    my_t.bind("<<TreeviewSelect>>", load_form)

    def save():
        g = lambda n: fields[n].get().strip()  # noqa: E731
        try:
            extra = {"name": g("name"), "category": g("category"), "server": g("server"),
                     "enabled": enabled_var.get(), "auto_buy": auto_var.get(),
                     "min_discount_pct": g("min_discount_pct") or 0,
                     "min_price": g("min_price") or 0, "budget": g("budget") or 0}
            svc.add(g("key"), g("max_price") or None, g("target_price") or None, **extra)
        except ValueError as ex:
            messagebox.showerror("Ошибка", str(ex))
            return
        cat_box["values"] = [c["key"] for c in db.list_categories()]

    def remove():
        k = selected_key()
        if k and messagebox.askyesno("Удалить", f"Удалить «{k}» из отслеживаний?"):
            svc.remove(k)

    def toggle():
        k = selected_key()
        it = db.get_item(k) if k else None
        if it:
            svc.set_enabled(it.model_key, not it.enabled)

    def show_history():
        k = selected_key()
        it = db.get_item(k) if k else None
        if not it:
            return
        srv = it.server or engine.server
        rows = db.price_history(it.model_key, srv, 200)
        w = tk.Toplevel(root)
        w.title(f"История цен — {it.title} · {srv}")
        w.geometry("760x520")
        cv = tk.Canvas(w, height=200, bg="white")
        cv.pack(fill="x", padx=6, pady=6)
        pts = [r["min"] for r in reversed(rows) if r["min"]]
        if len(pts) > 1:
            lo, hi = min(pts), max(pts)
            span = (hi - lo) or 1
            W, H = 740, 190
            xy = [(10 + i * (W - 20) / (len(pts) - 1), H - 10 - (p - lo) / span * (H - 20)) for i, p in enumerate(pts)]
            cv.create_line(*[c for xy_ in xy for c in xy_], fill="#1f6feb", width=2)
            cv.create_text(40, 12, text=f"макс {fmt(hi)}", anchor="w")
            cv.create_text(40, H - 4, text=f"мин {fmt(lo)}", anchor="w")
        else:
            cv.create_text(370, 100, text="Недостаточно данных для графика")
        t = table(w, ("Время", "Источник", "Мин.", "Средняя", "Медиана", "Объявлений"), (120, 100, 110, 110, 110, 90))
        t.pack(fill="both", expand=True, padx=6, pady=6)
        for r in rows:
            t.insert("", "end", values=(_ts(r["ts"]), r["source"], fmt(r["min"]), fmt(r["avg"]),
                                        fmt(r["median"]), r["n"]))

    bar = ttk.Frame(f_my)
    bar.pack(fill="x")
    for txt, cmd in (("💾 Добавить / сохранить", save), ("🗑 Удалить", remove),
                     ("⏯ Вкл/выкл мониторинг", toggle), ("📈 История цен", show_history)):
        ttk.Button(bar, text=txt, command=cmd).pack(side="left", padx=3, pady=3)

    # ---------- найденные предложения ----------
    f_find = ttk.Frame(nb)
    nb.add(f_find, text="Найденные предложения")
    sbar = ttk.Frame(f_find)
    sbar.pack(fill="x")
    ttk.Label(sbar, text="Сортировка:").pack(side="left")
    sort_var = tk.StringVar(value="По выгодности")
    ttk.Combobox(sbar, textvariable=sort_var, values=list(SORTS), state="readonly", width=26).pack(side="left", padx=4)
    ttk.Label(sbar, text="(двойной щелчок — открыть ссылку)").pack(side="left", padx=8)
    find_t = table(f_find, ("Время", "Категория", "Объект", "Сервер", "Цена", "Эталон", "Выгода %", "Цель", "Ссылка"),
                   (100, 100, 170, 90, 110, 110, 80, 50, 300))
    find_t.pack(fill="both", expand=True)

    def open_link(_e=None):
        v = find_t.item(find_t.focus(), "values")
        if v and str(v[-1]).startswith("http"):
            webbrowser.open(v[-1])

    find_t.bind("<Double-1>", open_link)

    # ---------- категории ----------
    f_cat = ttk.Frame(nb)
    nb.add(f_cat, text="Категории")
    cat_t = table(f_cat, ("Ключ", "Название", "Позиций", "Создана автоматически"), (160, 260, 90, 170))
    cat_t.pack(fill="both", expand=True)
    cf = ttk.Frame(f_cat, padding=4)
    cf.pack(fill="x")
    c_key, c_name = tk.StringVar(), tk.StringVar()
    ttk.Label(cf, text="Новая категория, ключ:").pack(side="left")
    ttk.Entry(cf, textvariable=c_key, width=16).pack(side="left", padx=4)
    ttk.Label(cf, text="название:").pack(side="left")
    ttk.Entry(cf, textvariable=c_name, width=24).pack(side="left", padx=4)

    def add_cat():
        if c_key.get().strip():
            db.add_category(c_key.get().strip(), c_name.get().strip() or c_key.get().strip())
            cat_box["values"] = [c["key"] for c in db.list_categories()]
            c_key.set("")
            c_name.set("")

    def del_cat():
        sel = cat_t.selection()
        if sel and not db.remove_category(sel[0]):
            messagebox.showinfo("Нельзя удалить", "В категории есть позиции (или её нет).")

    ttk.Button(cf, text="Добавить", command=add_cat).pack(side="left", padx=4)
    ttk.Button(cf, text="Удалить выбранную", command=del_cat).pack(side="left")

    # ---------- покупки ----------
    f_buy = ttk.Frame(nb)
    nb.add(f_buy, text="История покупок")
    buy_t = table(f_buy, ("Время", "Категория", "Объект", "Цена"), (130, 120, 260, 140))
    buy_t.pack(fill="both", expand=True)
    bf = ttk.Frame(f_buy, padding=4)
    bf.pack(fill="x")
    b_key, b_price = tk.StringVar(), tk.StringVar()
    ttk.Label(bf, text="Купил (ключ):").pack(side="left")
    ttk.Entry(bf, textvariable=b_key, width=22).pack(side="left", padx=4)
    ttk.Entry(bf, textvariable=b_price, width=14).pack(side="left", padx=4)

    def bought():
        try:
            db.add_purchase(b_key.get().strip(), parse_price(b_price.get()))
            b_key.set("")
            b_price.set("")
        except ValueError as ex:
            messagebox.showerror("Ошибка", str(ex))

    ttk.Button(bf, text="Записать покупку", command=bought).pack(side="left")

    # ---------- настройки ----------
    f_set = ttk.Frame(nb, padding=12)
    nb.add(f_set, text="Настройки")
    ttk.Label(f_set, text=f"Основной сервер (по умолчанию {DEFAULT_SERVER}):").grid(row=0, column=0, sticky="w")
    srv_var = tk.StringVar(value=engine.server)
    srv = ttk.Combobox(f_set, textvariable=srv_var, values=SERVERS, width=22)
    srv.grid(row=0, column=1, padx=6)
    srv_info = tk.StringVar()

    def apply_server(_e=None):
        try:
            engine.set_server(srv_var.get())
        except ValueError as ex:
            messagebox.showerror("Ошибка", str(ex))

    def reset_server():
        engine.reset_server()
        srv_var.set(engine.server)

    srv.bind("<<ComboboxSelected>>", apply_server)
    srv.bind("<Return>", apply_server)
    ttk.Button(f_set, text="Применить", command=apply_server).grid(row=0, column=2, padx=4)
    ttk.Button(f_set, text=f"Сбросить на {DEFAULT_SERVER}", command=reset_server).grid(row=0, column=3)
    ttk.Label(f_set, textvariable=srv_info).grid(row=1, column=0, columnspan=4, sticky="w", pady=6)
    ttk.Label(f_set, text="Общий бюджет (0 = без лимита):").grid(row=2, column=0, sticky="w")
    bud_var = tk.StringVar(value=str(engine.budget))
    ttk.Entry(f_set, textvariable=bud_var, width=18).grid(row=2, column=1, padx=6, sticky="w")

    def apply_budget():
        try:
            engine.set_budget(parse_price(bud_var.get()))
        except ValueError as ex:
            messagebox.showerror("Ошибка", str(ex))

    ttk.Button(f_set, text="Применить", command=apply_budget).grid(row=2, column=2, padx=4)

    # ---------- обновление ----------
    def refresh():
        left = engine.remaining_budget()
        status.set(f"{'⏸ пауза' if engine.paused else '▶ работает'} · сервер: {engine.server} · бюджет: "
                   f"{'∞' if left is None else fmt(left)} · оповещений: {engine.session_alerts}")
        srv_info.set("Сервер выбран вручную." if db.get_setting("server_override") else "Используется сервер по умолчанию.")
        sel = my_t.selection()
        my_t.delete(*my_t.get_children())
        for i in db.list_items():
            s = db.last_stats(i.model_key, i.server or engine.server)
            my_t.insert("", "end", iid=i.model_key, values=(
                i.model_key, i.name, i.category, i.server or "(общий)", fmt(i.max_price), fmt(i.target_price or None),
                f"{i.min_discount_pct:g}" if i.min_discount_pct else "", fmt(i.min_price or None),
                fmt(i.budget or None), fmt(s.min) if s else "—", fmt(s.avg) if s else "—", "✔" if i.enabled else "—"))
        if sel and my_t.exists(sel[0]):
            my_t.selection_set(sel[0])
        find_t.delete(*find_t.get_children())
        for f in db.list_findings(200, sort=SORTS[sort_var.get()], server=engine.server):
            find_t.insert("", "end", values=(
                _ts(f["ts"]), engine.category_name(f.get("category") or ""), f["note"] or f["model_key"], f["server"],
                fmt(f["price"]), fmt(f["reference"]), f["discount_pct"] if f["discount_pct"] is not None else "",
                "🎯" if f["target_hit"] else "", f["url"]))
        cat_t.delete(*cat_t.get_children())
        for c in db.list_categories():
            cat_t.insert("", "end", iid=c["key"], values=(c["key"], c["name"], len(db.list_items(category=c["key"])),
                                                          "да" if c["auto"] else ""))
        buy_t.delete(*buy_t.get_children())
        for p in db.list_purchases(100):
            buy_t.insert("", "end", values=(_ts(p["ts"]), engine.category_name(p.get("category") or ""),
                                            p["model_key"], fmt(p["price"])))
        root.after(3000, refresh)

    refresh()
    root.protocol("WM_DELETE_WINDOW", lambda: (engine.request_shutdown(), root.destroy()))
    root.mainloop()
