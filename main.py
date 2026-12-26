import os, sys, json, threading, datetime as dt
from html import escape
from PySide6.QtCore import Qt, QTimer, QObject, Signal, QPointF
from PySide6.QtGui import QCursor, QPainter, QPen, QColor, QPixmap
from PySide6.QtWidgets import *
from pynput import keyboard, mouse
from PIL import Image, ImageDraw, ImageFont
import config, db, provider, scanner, image_cache

PINK, GOOD, BAD = "#e8b4c4", "#8fd6a8", "#f07f88"
QSS = f"""*{{color:#eee6ea;font:13px 'Segoe UI';}} QWidget{{background:#121012;}}
QFrame#card{{background:#1a1619;border:1px solid #332b30;border-radius:8px;}} QFrame#card QLabel{{background:transparent;border:0;}}
QPushButton,QLineEdit,QComboBox,QSpinBox,QPlainTextEdit,QListWidget,QTableWidget,QHeaderView::section{{background:#1a1619;border:1px solid #332b30;border-radius:5px;padding:4px;}}
QPushButton:checked{{background:{PINK};color:#121012;}} QPushButton:hover,*:focus{{border-color:{PINK};}}
QTabBar::tab{{padding:7px 9px;}} QTabBar::tab:selected{{color:{PINK};border-bottom:2px solid {PINK};}} QTabWidget::pane{{border:0;}}"""

def money(v): return f"${v:,}".replace(",", " ")
def button(text, fn, check=False):
    b = QPushButton(text); b.setCheckable(check); b.clicked.connect(fn); return b
def card(*widgets):
    f = QFrame(objectName="card"); l = QVBoxLayout(f)
    for w in widgets: l.addWidget(w)
    return f
def table(head):
    t = QTableWidget(0, len(head)); t.setHorizontalHeaderLabels(head)
    t.setEditTriggers(QTableWidget.NoEditTriggers); t.setSelectionBehavior(QTableWidget.SelectRows)
    t.verticalHeader().hide(); t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch); return t
def fill(t, rows):
    t.setSortingEnabled(False); t.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            it = QTableWidgetItem(); it.setData(Qt.DisplayRole, v); t.setItem(i, j, it)
    t.setSortingEnabled(True)

class Chart(QWidget):
    data = []
    def paintEvent(self, _):
        if len(self.data) < 2: return
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); p.setPen(QPen(QColor(PINK), 2))
        lo, hi = min(self.data), max(self.data); w, h = self.width()-8, self.height()-28
        p.drawPolyline([QPointF(4+w*i/(len(self.data)-1), 14+h*(1-(v-lo)/((hi-lo) or 1))) for i, v in enumerate(self.data)])
        p.drawText(4, 11, money(hi)); p.drawText(4, self.height()-2, money(lo))

class Bus(QObject):
    toggle = Signal(); add = Signal(); result = Signal(object); status = Signal(str); photo = Signal(int, str, str)

class Popup(QFrame):
    def __init__(self, add):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("card"); self.setAttribute(Qt.WA_ShowWithoutActivating)
        l = QVBoxLayout(self); self.text = QLabel(); l.addWidget(self.text); l.addWidget(button("В мой закуп (F6)", add))
        self.timer = QTimer(self, singleShot=True, timeout=self.hide)
    def show_at(self, html):
        self.text.setText(html); self.adjustSize(); c = QCursor.pos()
        self.move(c.x()-self.width()-16, c.y()+8); self.show(); self.timer.start(5000)

class Main(QWidget):
    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.cfg = config.load(); self.bus = Bus(); self.item = None; self.last = None
        self.photo_cache = {}; self.photo_pending = set()
        self.busy = self.loading = False; self.resize(680, 520); self.popup = Popup(self.add_last)
        root = QVBoxLayout(self); top = QHBoxLayout(); root.addLayout(top)
        top.addWidget(QLabel(f"<b style='color:{PINK};font-size:16px'>Перекуп</b>")); top.addStretch()
        self.server = QComboBox(); self.server.addItems(self.cfg["servers"]); self.server.setCurrentText(self.cfg["server"])
        self.server.currentTextChanged.connect(self.set_server); top.addWidget(self.server)
        pin = button("Поверх", self.pin, True); pin.setChecked(True); top.addWidget(pin)
        top.addWidget(button("—", self.compact)); top.addWidget(button("✕", QApplication.quit))
        self.tabs = QTabWidget(); root.addWidget(self.tabs)
        self.build_tabs()
        self.status = QLabel("Каталог: ещё не обновлялся")
        self.ocr_status = QLabel("OCR: ожидание")
        bottom = QHBoxLayout(); bottom.addWidget(self.status, 1); bottom.addWidget(self.ocr_status)
        bottom.addWidget(QSizeGrip(self)); root.addLayout(bottom)
        self.bus.status.connect(self.on_status); self.bus.result.connect(self.on_result)
        self.bus.photo.connect(self.on_photo)
        self.bus.toggle.connect(self.auto.click); self.bus.add.connect(self.add_last)
        self.mouse = mouse.Controller(); self.pos = (0, 0); self.still = 0; self.done = True
        QTimer(self, timeout=self.tick).start(50)
        QTimer(self, timeout=self.refresh).start(self.cfg["interval_min"]*60000)
        self.keys = keyboard.GlobalHotKeys({"<f4>": self.bus.toggle.emit, "<f6>": self.bus.add.emit}); self.keys.start()
        self.reload()

    def build_tabs(self):
        def page(name, *items):
            w = QWidget(); l = QVBoxLayout(w)
            for i in items: l.addWidget(i)
            self.tabs.addTab(w, name)
        self.summary = QLabel(); self.summary.setWordWrap(True)
        page("Главный", card(self.summary), button("Обновить цены сейчас", self.refresh))
        s = QWidget(); g = QGridLayout(s)
        self.search = QLineEdit(placeholderText="Название предмета", clearButtonEnabled=True)
        self.search.textChanged.connect(self.find); self.auto = button("Сканер по наведению (F4)", lambda: None, True)
        self.found = QListWidget(); self.found.currentItemChanged.connect(lambda i, _: i and self.select(i.data(Qt.UserRole)))
        self.title = QLabel("Выберите предмет"); self.title.setWordWrap(True)
        self.image = QLabel("Фото не предоставлено\nисточником Majestic")
        self.image.setTextFormat(Qt.PlainText); self.image.setAlignment(Qt.AlignCenter); self.image.setMinimumSize(150, 120)
        self.image.setStyleSheet("background:#1a1619;border:1px dashed #51434b;border-radius:8px;color:#a99ba2;")
        self.period = QComboBox(); self.period.addItems(["Неделя", "Месяц"]); self.period.currentIndexChanged.connect(lambda: self.select(self.item))
        self.avg = QLabel()
        self.market_price = QLabel("Значение из каталога: выберите предмет")
        self.history_label = QLabel("История: наблюдаемые агрегатные снимки источника (не отдельные продажи; максимум 1 в день)")
        self.price = QSpinBox(maximum=2_000_000_000, prefix="$ ")
        self.price.valueChanged.connect(self.update_profit)
        self.profit = QLabel("Введите цену покупки")
        self.chart = Chart(); self.chart.setMinimumHeight(130)
        g.addWidget(self.search, 0, 0); g.addWidget(self.auto, 0, 1); g.addWidget(self.found, 1, 0)
        g.addWidget(card(self.image, self.title), 2, 0)
        g.addWidget(card(self.period, self.market_price, self.avg, self.history_label,
                         QLabel("Цена покупки (или цена с экрана OCR)"),
                         self.price, self.profit, button("В мой закуп", self.add_current), self.chart), 1, 1, 2, 1)
        g.addWidget(button("Тест: загрузить картинку тултипа", self.simulate), 3, 0, 1, 2); self.tabs.addTab(s, "Поисковик")
        self.buys = table(["№", "Предмет", "Себестоимость", "Дата"])
        page("Мой закуп", self.buys, button("Продать выбранное", self.sell))
        self.sales = table(["Предмет", "Куплено за", "Продано за", "Прибыль", "ROI %", "Дата"]); page("Продажи", self.sales)
        self.filter = QLineEdit(placeholderText="Фильтр по названию или категории"); self.filter.textChanged.connect(self.reload)
        self.prices = table([
            "Предмет", "Среднее снимков 30д", "Мин.", "Δ к последней оценке %", "Тренд %",
            "Продаж / качество",
        ]); page("Цены", self.filter, self.prices)
        self.editor = QPlainTextEdit(json.dumps(self.cfg, ensure_ascii=False, indent=2))
        self.catalog_url = QLineEdit(self.cfg["source"].get("url", ""), placeholderText="https://example.com/api/items?server={server}")
        self.catalog_mode = QComboBox(); self.catalog_mode.addItem("JSON", "json"); self.catalog_mode.addItem("HTML", "html")
        self.catalog_mode.addItem("Majestic Market — одежда", "majestic")
        self.catalog_mode.setCurrentIndex(max(0, self.catalog_mode.findData(self.cfg["source"].get("mode", "json"))))
        self.catalog_mode.currentIndexChanged.connect(self.apply_catalog_mode)
        self.servers_list = QListWidget(); self.servers_list.addItems(self.cfg["servers"])
        self.servers_list.setMaximumHeight(100)
        if self.cfg["server"]:
            matches = self.servers_list.findItems(self.cfg["server"], Qt.MatchExactly)
            if matches: self.servers_list.setCurrentItem(matches[0])
        self.new_server = QLineEdit(placeholderText="Название сервера")
        server_controls = QHBoxLayout(); server_controls.addWidget(self.new_server)
        server_controls.addWidget(button("Добавить сервер", self.add_server))
        server_controls.addWidget(button("Удалить выбранный", self.remove_server))
        server_row = QWidget(); server_row.setLayout(server_controls)
        page("Настройки", QLabel("URL каталога (поддерживается {server} в URL)"), self.catalog_url,
             QLabel("Формат ответа"), self.catalog_mode, QLabel("Серверы — выберите активный сверху"),
             self.servers_list, server_row, QLabel("Дополнительные параметры (JSON)"), self.editor,
             button("Сохранить настройки", self.save))
        self.editor.setMaximumHeight(140)

    def set_server(self, s):
        if s not in self.cfg["servers"] and self.catalog_mode.currentData() == "majestic":
            self.status.setText("Сначала сохраните пресет Majestic Market")
            return
        self.cfg["server"] = s; config.save(self.cfg); self.item = self.last = None; self.reload(); self.refresh()

    def apply_catalog_mode(self, *_):
        if self.catalog_mode.currentData() != "majestic":
            return
        self.catalog_url.setText(provider.MAJESTIC_URL_TEMPLATE)
        servers = list(provider.MAJESTIC_SERVER_IDS)
        self.servers_list.clear(); self.servers_list.addItems(servers)
        active = self.server.currentText() if self.server.currentText() in servers else servers[0]
        self.server.blockSignals(True); self.server.clear(); self.server.addItems(servers)
        self.server.setCurrentText(active); self.server.blockSignals(False)
        matches = self.servers_list.findItems(active, Qt.MatchExactly)
        if matches: self.servers_list.setCurrentItem(matches[0])
    def pin(self, on): self.setWindowFlag(Qt.WindowStaysOnTopHint, on); self.show()
    def compact(self):
        v = self.tabs.isVisible(); self.tabs.setVisible(not v)
        if v: self.full = self.size(); self.resize(self.width(), 80)
        else: self.resize(self.full)
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() < 50: self.windowHandle().startSystemMove()
    def save(self):
        try: new = json.loads(self.editor.toPlainText())
        except ValueError as e: return self.status.setText(f"Ошибка JSON: {e}")
        if not isinstance(new, dict): return self.status.setText("Настройки должны быть JSON-объектом")
        if not isinstance(new.get("source", {}), dict):
            return self.status.setText("Параметр source должен быть JSON-объектом")
        servers = list(dict.fromkeys(self.servers_list.item(i).text().strip()
                                     for i in range(self.servers_list.count())
                                     if self.servers_list.item(i).text().strip()))
        if not servers: return self.status.setText("Добавьте хотя бы один сервер")
        new.setdefault("source", {})["url"] = self.catalog_url.text().strip()
        new["source"]["mode"] = self.catalog_mode.currentData()
        new["servers"] = servers
        if self.server.currentText() in servers:
            new["server"] = self.server.currentText()
        elif new.get("server") not in servers:
            new["server"] = servers[0]
        config.save(new); self.cfg = config.load()
        self.editor.setPlainText(json.dumps(self.cfg, ensure_ascii=False, indent=2))
        self.catalog_url.setText(self.cfg["source"].get("url", ""))
        self.catalog_mode.blockSignals(True)
        self.catalog_mode.setCurrentIndex(max(0, self.catalog_mode.findData(self.cfg["source"].get("mode", "json"))))
        self.catalog_mode.blockSignals(False)
        self.servers_list.clear(); self.servers_list.addItems(self.cfg["servers"])
        self.server.blockSignals(True); self.server.clear(); self.server.addItems(self.cfg["servers"])
        self.server.setCurrentText(self.cfg["server"]); self.server.blockSignals(False); self.reload(); self.refresh()

    def add_server(self):
        name = self.new_server.text().strip()
        if not name: return self.status.setText("Введите название сервера")
        if any(self.servers_list.item(i).text().casefold() == name.casefold()
               for i in range(self.servers_list.count())):
            return self.status.setText("Такой сервер уже добавлен")
        self.servers_list.addItem(name); self.new_server.clear()

    def remove_server(self):
        row = self.servers_list.currentRow()
        if row < 0: return self.status.setText("Выберите сервер для удаления")
        if self.servers_list.count() < 2: return self.status.setText("Нельзя удалить последний сервер")
        self.servers_list.takeItem(row)

    def refresh(self):
        if self.loading: return
        self.loading = True; self.status.setText("Каталог: обновление…"); cfg = dict(self.cfg)
        def work():
            try: msg = provider.refresh(cfg)
            except Exception as e: msg = f"Не удалось обновить: {e}"
            self.bus.status.emit(msg)
        threading.Thread(target=work, daemon=True).start()
    def on_status(self, msg):
        self.loading = False
        self.status.setText(f"Каталог: {msg[:150]}")
        self.status.setToolTip(msg); self.reload()

    def reload(self, *_):
        market_rows = db.catalog_rows(self.cfg["server"], 30)
        self.names = {row[0]: row[1] for row in market_rows}
        self.display_names = {}
        for row in market_rows:
            iid, name, category = row[:3]
            suffix = category[4:] if category and category.startswith("ID: ") else (
                category if category and category.startswith("Вариант без ID") else None
            )
            self.display_names[iid] = f"{name} [{suffix}]" if suffix else name
        fee = 1-self.cfg["fee_percent"]/100
        rows = db.q("SELECT id,name,buy_price,bought_at,sell_price,sold_at FROM purchases")
        fill(self.buys, [(r[0], r[1], r[2], r[3][:10]) for r in rows if r[5] is None])
        sold = [(r[1], r[2], r[4], round(r[4]*fee-r[2]), round((r[4]*fee-r[2])/r[2]*100, 1) if r[2] else 0, r[5][:10]) for r in rows if r[5]]
        fill(self.sales, sold)
        self.summary.setText(f"Предметов в кэше: {len(self.names)}<br>В закупе: {money(sum(r[2] for r in rows if r[5] is None))}<br>Чистая прибыль: <b style='color:{PINK}'>{money(sum(s[3] for s in sold))}</b>")
        out = []; f = self.filter.text().lower()
        for row in market_rows:
            _, name, category, avg, low, count, week_avg, latest, _, _, sold_count = row
            if f not in f"{name} {category or ''}".lower(): continue
            if count:
                sales_status = (
                    f"{sold_count}{db.confidence_label(sold_count)}"
                    if sold_count is not None else "не указано"
                )
                out.append((
                    name, avg, low, round((avg-latest)/avg*100, 1) if avg and latest else 0,
                    round((week_avg-avg)/avg*100, 1) if avg and week_avg else 0, sales_status,
                ))
        fill(self.prices, out); self.find()

    def find(self, *_):
        t = scanner.norm(self.search.text()); self.found.clear()
        for i, n in list(
            (i, n) for i, n in self.names.items()
            if t in scanner.norm(n) or t in scanner.norm(self.display_names.get(i, n))
        )[:50]:
            it = QListWidgetItem(self.display_names.get(i, n)); it.setData(Qt.UserRole, i); self.found.addItem(it)
    def select(self, iid):
        if iid not in self.names: return
        changed_item = self.item != iid
        self.item = iid
        if changed_item: self.price.setValue(0)
        days = 7 if self.period.currentIndex() == 0 else 30
        avg, low, cnt = db.stats(iid, days)
        cat, url, photo_url = db.q("SELECT category,url,image FROM items WHERE id=?", (iid,))[0]
        current_avg = db.latest_price(iid) or avg
        market_min, market_max, sold_count = db.market_details(iid)
        self.title.setTextFormat(Qt.RichText); self.title.setOpenExternalLinks(True)
        title_name, title_category = escape(self.names[iid]), escape(cat or "Без категории")
        safe_url = escape(url, quote=True) if url else ""
        self.title.setText(f"<b>{title_name}</b><br>{title_category}" + (f"<br><a href='{safe_url}' style='color:{PINK}'>Открыть на сайте</a>" if url else ""))
        self.image.setPixmap(QPixmap())
        self.image.setTextFormat(Qt.PlainText)
        self.image.setText(f"Фото недоступно\n{self.names[iid]}\nНет в данных каталога")
        if photo_url:
            self.load_photo(iid, photo_url)
        self.market_value = current_avg
        source_label = (
            "Среднее источника (не цена активного объявления)"
            if self.cfg["source"].get("mode") == "majestic" else "Значение из каталога"
        )
        self.market_price.setText(f"{source_label}: {money(current_avg)}")
        details = f"Среднее снимков за период {money(avg)}, минимум {money(market_min if market_min is not None else low)}"
        if market_max is not None: details += f", максимум {money(market_max)}"
        if sold_count is not None:
            details += f", продаж: {sold_count}{db.confidence_label(sold_count)}"
        self.avg.setText(
            f"<span style='font-size:22px;color:{PINK}'>{money(current_avg)}</span><br>"
            f"{details}, дней со снимком: {cnt}"
        )
        self.history_label.setText("История: наблюдаемые агрегатные снимки источника (не отдельные продажи; максимум 1 в день)")
        self.chart.data = [p for _, p in db.history(iid, days)]; self.chart.update()
        self.update_profit()

    def load_photo(self, iid, url):
        if iid in self.photo_cache:
            path = self.photo_cache[iid]
            pixmap = QPixmap(path)
            if not pixmap.isNull():
                self.image.setPixmap(pixmap.scaled(
                    self.image.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
                return
            self.photo_cache.pop(iid, None)
        if iid in self.photo_pending:
            return
        self.photo_pending.add(iid)
        def work():
            try:
                path, error = image_cache.cache_image(url), ""
            except Exception as exc:
                path, error = "", str(exc)
            self.bus.photo.emit(iid, path, error)
        threading.Thread(target=work, daemon=True).start()

    def on_photo(self, iid, path, error):
        self.photo_pending.discard(iid)
        if self.item != iid:
            return
        pixmap = QPixmap(path) if path else QPixmap()
        if pixmap.isNull():
            self.image.setText(f"Фото недоступно\n{self.names.get(iid, '')}\n{error[:100]}")
            return
        self.photo_cache[iid] = path
        self.image.setPixmap(pixmap.scaled(
            self.image.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def update_profit(self, *_):
        market = getattr(self, "market_value", 0)
        buy_price = self.price.value()
        if not market or not buy_price:
            self.profit.setText("Введите цену покупки для расчёта прибыли")
            return
        net = round(market*(1-self.cfg["fee_percent"]/100)-buy_price)
        roi = net/buy_price*100
        color = GOOD if net >= 0 else BAD
        self.profit.setText(
            f"<span style='color:{color}'>Расчёт по оценке источника: {money(net)} ({roi:+.1f}%)</span>"
        )
    def add_current(self):
        if self.item and self.price.value():
            db.buy(self.item, self.names[self.item], self.price.value()); self.reload(); self.status.setText("Добавлено в закуп")
    def add_last(self):
        if self.last and self.last[2]:
            db.buy(*self.last); self.last = None; self.popup.hide(); self.reload(); self.status.setText("Добавлено в закуп")
        else: self.status.setText("Нет распознанной цены для добавления")
    def sell(self):
        r = self.buys.currentRow()
        if r < 0: return
        price, ok = QInputDialog.getInt(self, "Продажа", "Цена продажи, $", 0, 0, 2_000_000_000)
        if ok: db.q("UPDATE purchases SET sell_price=?,sold_at=? WHERE id=?", (price, db.now(), int(self.buys.item(r, 0).text()))); self.reload()

    def scan(self, make_image):
        if self.busy: return
        self.busy = True; self.ocr_status.setText("OCR: распознавание…")
        names, cfg = dict(self.names), dict(self.cfg)
        def work():
            try: res = scanner.analyze(make_image(), names, cfg)
            except Exception as e: res = e
            self.bus.result.emit(res)
        threading.Thread(target=work, daemon=True).start()
    def simulate(self):
        f, _ = QFileDialog.getOpenFileName(self, "Картинка тултипа", "", "Изображения (*.png *.jpg)")
        if f: self.scan(lambda: Image.open(f).convert("RGB"))
    def tick(self):
        p = tuple(map(int, self.mouse.position))
        if abs(p[0]-self.pos[0])+abs(p[1]-self.pos[1]) > 4: self.pos, self.still, self.done = p, 0, False; return
        self.still += 50
        if self.auto.isChecked() and not self.done and self.still >= self.cfg["hover_ms"] and not self.busy:
            if QApplication.widgetAt(QCursor.pos()) is None:
                self.done = True; reg = self.cfg["region"]; self.scan(lambda: scanner.grab(*p, reg))
    def on_result(self, res):
        self.busy = False; self.last = None
        if isinstance(res, Exception): return self.ocr_status.setText(f"OCR: ошибка — {res}"[:90])
        hit, price = res
        if not hit: return self.ocr_status.setText("OCR: предмет не распознан")
        name, score, iid = hit
        if iid is None:
            self.ocr_status.setText(f"OCR: {name} — несколько вариантов; выберите предмет вручную")
            return
        if iid not in self.names:
            self.ocr_status.setText(f"OCR: {name} не найден в кэше сервера")
            return
        avg, low, _ = db.stats(iid, 30); avg = db.latest_price(iid) or avg
        market_min, market_max, sold_count = db.market_details(iid)
        self.last = (iid, name, price); self.select(iid)
        diff = ""
        if price is not None:
            self.price.setValue(price)
            if avg:
                d = price-avg; diff = f"<br><b style='color:{GOOD if d <= 0 else BAD}'>{'+' if d > 0 else '−'}{money(abs(d))} ({d/avg*100:+.1f}%)</b>"
        details = f", мин.: {money(market_min if market_min is not None else low)}"
        if market_max is not None: details += f", макс.: {money(market_max)}"
        if sold_count is not None:
            details += f", продаж: {sold_count}{db.confidence_label(sold_count)}"
        source_label = (
            "Среднее источника (не цена активного объявления)"
            if self.cfg["source"].get("mode") == "majestic" else "Значение из каталога"
        )
        self.popup.show_at(
            f"<b>{escape(name)}</b> ({score:.0f}%)<br>Сервер: {self.cfg['server']}"
            f"<br>На экране: {money(price) if price is not None else 'нет цены'}"
            f"<br>{source_label}: {money(avg)}{details}{diff}"
        )
        self.ocr_status.setText(f"OCR: {name} ({score:.0f}%)")

def demo():
    db.FILE = "demo.db"; db.init()
    for name, base in (("Кожаная куртка", 12000), ("Кроссовки Air Classic", 8500), ("Золотые часы", 45000)):
        for d in range(30):
            ts = (dt.datetime.now()-dt.timedelta(days=d, minutes=5)).isoformat(timespec="minutes")
            db.upsert(config.load()["server"], {"name": name, "price": base+(d*37 % 11)*base//100, "date": ts, "category": "Одежда"})
    img = Image.new("RGB", (420, 140), "#1a1619"); d = ImageDraw.Draw(img)
    for font in ("arial.ttf", "DejaVuSans.ttf"):
        try: f = ImageFont.truetype(font, 26); break
        except OSError: f = ImageFont.load_default()
    d.text((20, 25), "Кожаная куртка", font=f, fill="white"); d.text((20, 80), "Цена: $9 500", font=f, fill="white"); img.save("sample.png")

if __name__ == "__main__":
    os.chdir(config.BASE)
    if "--demo" in sys.argv: demo()
    else: db.init()
    app = QApplication(sys.argv); app.setStyleSheet(QSS); app.setQuitOnLastWindowClosed(False)
    w = Main(); w.show()
    if "--demo" not in sys.argv: w.refresh()
    sys.exit(app.exec())
