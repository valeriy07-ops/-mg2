"""SQLite-хранилище (stdlib sqlite3, потокобезопасное через Lock) + миграции схемы.

Версии схемы (PRAGMA user_version):
  0/1 — версия 1 (только транспорт: watches/stats_history/findings/purchases/settings)
  2   — универсальные Items: категории, поля фильтров, наблюдения объявлений, снимки рынка
Миграция идемпотентна и ничего не удаляет; перед первой миграцией непустой файловой БД
делается копия <файл>.v1.bak.
"""
from __future__ import annotations

import shutil
import sqlite3
import statistics
import threading
import time
from pathlib import Path

from .models import Item, Listing, ModelStats, norm

SCHEMA_VERSION = 2

SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS watches(
  model_key TEXT PRIMARY KEY, name TEXT DEFAULT '', max_price INTEGER NOT NULL,
  target_price INTEGER DEFAULT 0, enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS stats_history(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, server TEXT, model_key TEXT,
  quantity INTEGER, avg INTEGER, min INTEGER, max INTEGER, source TEXT);
CREATE INDEX IF NOT EXISTS ix_stats ON stats_history(model_key, server, ts);
CREATE TABLE IF NOT EXISTS findings(
  id INTEGER PRIMARY KEY AUTOINCREMENT, dedup_key TEXT UNIQUE, ts REAL, kind TEXT,
  server TEXT, model_key TEXT, price INTEGER, reference INTEGER, discount_pct REAL,
  target_hit INTEGER, url TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS purchases(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, model_key TEXT, price INTEGER, note TEXT);
"""

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS categories(
  key TEXT PRIMARY KEY, name TEXT NOT NULL, wiki_path TEXT DEFAULT '', auto INTEGER DEFAULT 0,
  created_ts REAL);
CREATE TABLE IF NOT EXISTS observations(
  listing_id TEXT, server TEXT, category TEXT, item TEXT, item_name TEXT, price INTEGER,
  available INTEGER, first_ts REAL, last_ts REAL, PRIMARY KEY(listing_id, server));
CREATE INDEX IF NOT EXISTS ix_obs ON observations(server, category, item, last_ts);
CREATE TABLE IF NOT EXISTS market_snapshots(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, server TEXT, category TEXT, item TEXT,
  n INTEGER, min INTEGER, avg INTEGER, median INTEGER);
CREATE INDEX IF NOT EXISTS ix_snap ON market_snapshots(server, item, ts);
"""

# Подсказки по умолчанию (НЕ ограничение: категории — свободные строки, новые создаются автоматически).
SEED_CATEGORIES = [
    ("car", "Автомобили"), ("moto", "Мотоциклы"), ("heli", "Вертолёты"), ("plane", "Самолёты"),
    ("boat", "Водный транспорт"), ("house", "Дома и недвижимость"), ("business", "Бизнесы"),
    ("weapon", "Оружие"), ("clothing", "Одежда и аксессуары"), ("item", "Игровые предметы"),
    ("other", "Другое"),
]

ITEM_COLS = ("model_key", "name", "max_price", "target_price", "enabled", "category", "server",
             "min_discount_pct", "min_price", "budget", "source_ref", "auto_buy")


def legacy_category(model_key: str) -> str:
    return model_key.split("/")[0] if "/" in model_key else ""


class Database:
    def __init__(self, path: str = ":memory:"):
        self.path = path
        self._lock = threading.RLock()
        self._c = sqlite3.connect(path, check_same_thread=False)
        self._c.row_factory = sqlite3.Row
        # SQLite lower() не понижает регистр кириллицы — используем casefold из Python
        self._c.create_function("cf", 1, lambda v: v.casefold() if isinstance(v, str) else v, deterministic=True)
        self._migrate()

    # ---------- миграции ----------
    def _cols(self, table: str) -> set[str]:
        return {r["name"] for r in self._c.execute(f"PRAGMA table_info({table})")}

    def _add_col(self, table: str, col: str, ddl: str) -> None:
        if col not in self._cols(table):
            self._c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")

    def _migrate(self) -> None:
        with self._lock:
            ver = self._c.execute("PRAGMA user_version").fetchone()[0]
            if (ver < SCHEMA_VERSION and self.path != ":memory:" and Path(self.path).exists()
                    and Path(self.path).stat().st_size > 0):
                had_data = self._c.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='watches'").fetchone()
                bak = Path(self.path + ".v1.bak")
                if had_data and not bak.exists():
                    self._c.commit()
                    shutil.copy2(self.path, bak)
            self._c.executescript(SCHEMA_V1)
            self._c.executescript(SCHEMA_V2)
            for col, ddl in (("category", "TEXT DEFAULT ''"), ("server", "TEXT DEFAULT ''"),
                             ("min_discount_pct", "REAL DEFAULT 0"), ("min_price", "INTEGER DEFAULT 0"),
                             ("budget", "INTEGER DEFAULT 0"), ("source_ref", "TEXT DEFAULT ''"),
                             ("auto_buy", "INTEGER DEFAULT 0")):
                self._add_col("watches", col, ddl)
            for t in ("stats_history", "findings", "purchases"):
                self._add_col(t, "category", "TEXT DEFAULT ''")
            if ver < SCHEMA_VERSION:
                self._backfill_v1()
            for k, n in SEED_CATEGORIES:
                self._c.execute("INSERT OR IGNORE INTO categories(key,name,auto,created_ts) VALUES(?,?,0,?)",
                                (k, n, time.time()))
            self._c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            self._c.commit()

    def _backfill_v1(self) -> None:
        """Старые записи были только про wiki-транспорт: ключ 'car/m7g70' -> категория car,
        страница wiki 'vehicles/car/m7g70'."""
        for r in self._c.execute("SELECT model_key FROM watches WHERE (category IS NULL OR category='')").fetchall():
            k = r["model_key"]
            cat = legacy_category(k)
            if cat:
                self._c.execute("UPDATE watches SET category=?, source_ref=CASE WHEN source_ref='' THEN ? ELSE "
                                "source_ref END WHERE model_key=?", (cat, "vehicles/" + k, k))
        for t in ("stats_history", "findings", "purchases"):
            for r in self._c.execute(f"SELECT DISTINCT model_key FROM {t} WHERE (category IS NULL OR category='')").fetchall():
                cat = legacy_category(r["model_key"] or "")
                if cat:
                    self._c.execute(f"UPDATE {t} SET category=? WHERE model_key=? AND (category IS NULL OR category='')",
                                    (cat, r["model_key"]))
        for r in self._c.execute("SELECT DISTINCT category FROM watches WHERE category!=''").fetchall():
            self._c.execute("INSERT OR IGNORE INTO categories(key,name,auto,created_ts) VALUES(?,?,1,?)",
                            (r["category"], r["category"], time.time()))

    def schema_version(self) -> int:
        return self._all("PRAGMA user_version")[0][0]

    # ---------- низкоуровневое ----------
    def _exec(self, sql: str, args: tuple = ()):
        with self._lock:
            cur = self._c.execute(sql, args)
            self._c.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()):
        with self._lock:
            return self._c.execute(sql, args).fetchall()

    # ---------- settings ----------
    def get_setting(self, key: str, default=None):
        r = self._all("SELECT value FROM settings WHERE key=?", (key,))
        return r[0]["value"] if r else default

    def set_setting(self, key: str, value) -> None:
        self._exec("INSERT INTO settings(key,value) VALUES(?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def del_setting(self, key: str) -> None:
        self._exec("DELETE FROM settings WHERE key=?", (key,))

    # ---------- категории ----------
    def add_category(self, key: str, name: str = "", wiki_path: str = "", auto: bool = False) -> None:
        self._exec("INSERT INTO categories(key,name,wiki_path,auto,created_ts) VALUES(?,?,?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET name=CASE WHEN excluded.name!='' THEN excluded.name "
                   "ELSE categories.name END, wiki_path=CASE WHEN excluded.wiki_path!='' THEN "
                   "excluded.wiki_path ELSE categories.wiki_path END",
                   (key, name or key, wiki_path, int(auto), time.time()))

    def ensure_category(self, key: str) -> bool:
        """Создаёт категорию, если её нет (новые категории рынка появляются автоматически)."""
        if not key or self._all("SELECT 1 FROM categories WHERE key=?", (key,)):
            return False
        self.add_category(key, key, auto=True)
        return True

    def list_categories(self) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM categories ORDER BY auto, name")]

    def remove_category(self, key: str) -> bool:
        if self._all("SELECT 1 FROM watches WHERE category=?", (key,)):
            return False
        return self._exec("DELETE FROM categories WHERE key=?", (key,)).rowcount > 0

    # ---------- items (watches) ----------
    def upsert_item(self, it: Item) -> None:
        if it.category:
            self.ensure_category(it.category)
        self._exec(
            "INSERT INTO watches(model_key,name,max_price,target_price,enabled,category,server,"
            "min_discount_pct,min_price,budget,source_ref,auto_buy) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(model_key) DO UPDATE SET name=excluded.name, max_price=excluded.max_price,"
            "target_price=excluded.target_price, enabled=excluded.enabled, category=excluded.category,"
            "server=excluded.server, min_discount_pct=excluded.min_discount_pct, min_price=excluded.min_price,"
            "budget=excluded.budget, source_ref=excluded.source_ref, auto_buy=excluded.auto_buy",
            (it.model_key, it.name, it.max_price, it.target_price, int(it.enabled), it.category, it.server,
             it.min_discount_pct, it.min_price, it.budget, it.source_ref, int(it.auto_buy)))

    upsert_watch = upsert_item  # совместимость

    def remove_item(self, key: str) -> bool:
        return self._exec("DELETE FROM watches WHERE model_key=?", (key,)).rowcount > 0

    remove_watch = remove_item

    @staticmethod
    def _row_item(r) -> Item:
        return Item(r["model_key"], r["max_price"], r["target_price"] or 0, bool(r["enabled"]), r["name"] or "",
                    r["category"] or "", r["server"] or "", r["min_discount_pct"] or 0.0, r["min_price"] or 0,
                    r["budget"] or 0, r["source_ref"] or "", bool(r["auto_buy"]))

    def get_item(self, key: str) -> Item | None:
        r = self._all("SELECT * FROM watches WHERE cf(model_key)=cf(?)", (key,))
        return self._row_item(r[0]) if r else None

    def list_items(self, only_enabled: bool = False, category: str | None = None) -> list[Item]:
        sql, args = "SELECT * FROM watches WHERE 1=1", []
        if only_enabled:
            sql += " AND enabled=1"
        if category:
            sql += " AND category=?"
            args.append(category)
        return [self._row_item(r) for r in self._all(sql + " ORDER BY category, model_key", tuple(args))]

    list_watches = list_items

    # ---------- история статистики (wiki) ----------
    def add_stats(self, s: ModelStats) -> None:
        self._exec("INSERT INTO stats_history(ts,server,model_key,quantity,avg,min,max,source,category)"
                   " VALUES(?,?,?,?,?,?,?,?,?)",
                   (s.ts, s.server, s.model_key, s.quantity, s.avg, s.min, s.max, s.source, s.category))

    def last_stats(self, model_key: str, server: str) -> ModelStats | None:
        r = self._all("SELECT * FROM stats_history WHERE model_key=? AND cf(server)=cf(?) "
                      "ORDER BY ts DESC, id DESC LIMIT 1", (model_key, server))
        return self._row_to_stats(r[0]) if r else None

    def stats_since(self, model_key: str, server: str, days: float) -> list[ModelStats]:
        r = self._all("SELECT * FROM stats_history WHERE model_key=? AND cf(server)=cf(?) AND ts>=? "
                      "ORDER BY ts", (model_key, server, time.time() - days * 86400))
        return [self._row_to_stats(x) for x in r]

    @staticmethod
    def _row_to_stats(r) -> ModelStats:
        return ModelStats(r["model_key"], r["server"], r["quantity"], r["avg"], r["min"], r["max"],
                          r["source"], r["ts"], r["category"] or "")

    # ---------- наблюдения объявлений и рыночная выборка ----------
    def observe(self, li: Listing, category: str) -> None:
        now = li.ts
        self._exec(
            "INSERT INTO observations(listing_id,server,category,item,item_name,price,available,first_ts,last_ts)"
            " VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(listing_id,server) DO UPDATE SET price=excluded.price,"
            "available=excluded.available, last_ts=excluded.last_ts, category=excluded.category,"
            "item=excluded.item, item_name=excluded.item_name",
            (li.id, li.server, category, norm(li.model_key), li.title, li.price, int(li.available), now, now))

    def market_sample(self, category: str, item: str, server: str, days: float,
                      exclude_id: str | None = None) -> list[int]:
        """Цены ТОЛЬКО сопоставимых объявлений: та же категория, тот же объект, тот же сервер."""
        r = self._all("SELECT price, listing_id FROM observations WHERE server=? AND category=? AND item=? "
                      "AND available=1 AND price>0 AND last_ts>=?",
                      (server, category, norm(item), time.time() - days * 86400))
        return [x["price"] for x in r if x["listing_id"] != exclude_id]

    def prune_observations(self, days: float = 30) -> None:
        self._exec("DELETE FROM observations WHERE last_ts<?", (time.time() - days * 86400,))

    def add_snapshot(self, server: str, category: str, item: str, prices: list[int]) -> None:
        if not prices:
            return
        last = self._all("SELECT min,avg,median,n FROM market_snapshots WHERE server=? AND item=? "
                         "ORDER BY ts DESC, id DESC LIMIT 1", (server, norm(item)))
        cur = (min(prices), int(statistics.mean(prices)), int(statistics.median(prices)), len(prices))
        if last and tuple(last[0]) == cur:
            return  # без изменений — не раздуваем историю
        self._exec("INSERT INTO market_snapshots(ts,server,category,item,n,min,avg,median) VALUES(?,?,?,?,?,?,?,?)",
                   (time.time(), server, category, norm(item), cur[3], cur[0], cur[1], cur[2]))

    def price_history(self, item: str, server: str, limit: int = 200) -> list[dict]:
        """Единая история: снимки по объявлениям + wiki-статистика (по ключу объекта)."""
        out = [dict(ts=r["ts"], source="объявления", n=r["n"], min=r["min"], avg=r["avg"], median=r["median"])
               for r in self._all("SELECT * FROM market_snapshots WHERE server=? AND item=? ORDER BY ts DESC LIMIT ?",
                                  (server, norm(item), limit))]
        for r in self._all("SELECT * FROM stats_history WHERE cf(model_key)=cf(?) AND cf(server)=cf(?) "
                           "ORDER BY ts DESC LIMIT ?", (item, server, limit)):
            out.append(dict(ts=r["ts"], source="wiki", n=r["quantity"], min=r["min"], avg=r["avg"], median=None))
        return sorted(out, key=lambda x: x["ts"], reverse=True)[:limit]

    # ---------- находки (дедупликация оповещений) ----------
    def add_finding(self, dedup_key: str, kind: str, server: str, model_key: str, price: int,
                    reference: int | None, discount_pct: float | None, target_hit: bool,
                    url: str = "", note: str = "", category: str = "") -> bool:
        """True, если запись новая; False — такое уже обрабатывалось (защита от дублей)."""
        try:
            self._exec("INSERT INTO findings(dedup_key,ts,kind,server,model_key,price,reference,"
                       "discount_pct,target_hit,url,note,category) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (dedup_key, time.time(), kind, server, model_key, price, reference,
                        discount_pct, int(target_hit), url, note, category))
            return True
        except sqlite3.IntegrityError:
            return False

    def list_findings(self, limit: int = 50, sort: str = "time", server: str | None = None) -> list[dict]:
        order = {"time": "ts DESC, id DESC", "benefit": "COALESCE(discount_pct,-1) DESC, ts DESC",
                 "price": "price ASC"}.get(sort, "ts DESC")
        where, args = "", []
        if server:
            where, args = "WHERE cf(server)=cf(?)", [server]
        return [dict(r) for r in self._all(f"SELECT * FROM findings {where} ORDER BY {order} LIMIT ?",
                                           tuple(args) + (limit,))]

    # ---------- покупки (ручные, фиксирует пользователь) ----------
    def add_purchase(self, model_key: str, price: int, note: str = "", category: str = "") -> None:
        if not category:
            it = self.get_item(model_key)
            category = it.category if it else ""
        self._exec("INSERT INTO purchases(ts,model_key,price,note,category) VALUES(?,?,?,?,?)",
                   (time.time(), model_key, price, note, category))

    def list_purchases(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM purchases ORDER BY ts DESC, id DESC LIMIT ?", (limit,))]

    def total_spent(self) -> int:
        return int(self._all("SELECT COALESCE(SUM(price),0) AS s FROM purchases")[0]["s"])

    def item_spent(self, model_key: str) -> int:
        return int(self._all("SELECT COALESCE(SUM(price),0) AS s FROM purchases WHERE cf(model_key)=cf(?)",
                             (model_key,))[0]["s"])
