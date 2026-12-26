"""SQLite-хранилище (stdlib sqlite3, потокобезопасное через Lock)."""
from __future__ import annotations

import sqlite3
import threading
import time

from .models import ModelStats, Watch

SCHEMA = """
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


class Database:
    def __init__(self, path: str = ":memory:"):
        self._lock = threading.RLock()
        self._c = sqlite3.connect(path, check_same_thread=False)
        self._c.row_factory = sqlite3.Row
        with self._lock:
            self._c.executescript(SCHEMA)
            self._c.commit()

    def _exec(self, sql: str, args: tuple = ()):
        with self._lock:
            cur = self._c.execute(sql, args)
            self._c.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()):
        with self._lock:
            return self._c.execute(sql, args).fetchall()

    # ---- settings ----
    def get_setting(self, key: str, default=None):
        r = self._all("SELECT value FROM settings WHERE key=?", (key,))
        return r[0]["value"] if r else default

    def set_setting(self, key: str, value) -> None:
        self._exec("INSERT INTO settings(key,value) VALUES(?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    # ---- watches ----
    def upsert_watch(self, w: Watch) -> None:
        self._exec(
            "INSERT INTO watches(model_key,name,max_price,target_price,enabled) VALUES(?,?,?,?,?) "
            "ON CONFLICT(model_key) DO UPDATE SET name=excluded.name, max_price=excluded.max_price,"
            "target_price=excluded.target_price, enabled=excluded.enabled",
            (w.model_key, w.name, w.max_price, w.target_price, int(w.enabled)))

    def remove_watch(self, model_key: str) -> bool:
        return self._exec("DELETE FROM watches WHERE model_key=?", (model_key,)).rowcount > 0

    def list_watches(self, only_enabled: bool = False) -> list[Watch]:
        rows = self._all("SELECT * FROM watches" + (" WHERE enabled=1" if only_enabled else "")
                         + " ORDER BY model_key")
        return [Watch(r["model_key"], r["max_price"], r["target_price"], bool(r["enabled"]), r["name"])
                for r in rows]

    # ---- stats history ----
    def add_stats(self, s: ModelStats) -> None:
        self._exec("INSERT INTO stats_history(ts,server,model_key,quantity,avg,min,max,source)"
                   " VALUES(?,?,?,?,?,?,?,?)",
                   (s.ts, s.server, s.model_key, s.quantity, s.avg, s.min, s.max, s.source))

    def last_stats(self, model_key: str, server: str) -> ModelStats | None:
        r = self._all("SELECT * FROM stats_history WHERE model_key=? AND server=? "
                      "ORDER BY ts DESC, id DESC LIMIT 1", (model_key, server))
        return self._row_to_stats(r[0]) if r else None

    def stats_since(self, model_key: str, server: str, days: float) -> list[ModelStats]:
        r = self._all("SELECT * FROM stats_history WHERE model_key=? AND server=? AND ts>=? ORDER BY ts",
                      (model_key, server, time.time() - days * 86400))
        return [self._row_to_stats(x) for x in r]

    @staticmethod
    def _row_to_stats(r) -> ModelStats:
        return ModelStats(r["model_key"], r["server"], r["quantity"], r["avg"], r["min"], r["max"],
                          r["source"], r["ts"])

    # ---- findings (дедупликация оповещений) ----
    def add_finding(self, dedup_key: str, kind: str, server: str, model_key: str, price: int,
                    reference: int | None, discount_pct: float | None, target_hit: bool,
                    url: str = "", note: str = "") -> bool:
        """True, если запись новая; False — такое уже обрабатывалось (защита от дублей)."""
        try:
            self._exec("INSERT INTO findings(dedup_key,ts,kind,server,model_key,price,reference,"
                       "discount_pct,target_hit,url,note) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (dedup_key, time.time(), kind, server, model_key, price, reference,
                        discount_pct, int(target_hit), url, note))
            return True
        except sqlite3.IntegrityError:
            return False

    def list_findings(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM findings ORDER BY ts DESC, id DESC LIMIT ?",
                                           (limit,))]

    # ---- purchases (ручные покупки, которые пользователь фиксирует сам) ----
    def add_purchase(self, model_key: str, price: int, note: str = "") -> None:
        self._exec("INSERT INTO purchases(ts,model_key,price,note) VALUES(?,?,?,?)",
                   (time.time(), model_key, price, note))

    def list_purchases(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self._all("SELECT * FROM purchases ORDER BY ts DESC, id DESC LIMIT ?",
                                           (limit,))]

    def total_spent(self) -> int:
        r = self._all("SELECT COALESCE(SUM(price),0) AS s FROM purchases")
        return int(r[0]["s"])
