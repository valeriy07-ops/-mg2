import sqlite3, datetime as dt
FILE = "perekup.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, server TEXT, name TEXT,
  category TEXT, url TEXT, image TEXT, market_min INTEGER, market_max INTEGER,
  sold_count INTEGER, UNIQUE(server,name));
CREATE TABLE IF NOT EXISTS prices(item_id INTEGER REFERENCES items(id), price INTEGER,
  ts TEXT, UNIQUE(item_id,ts,price));
CREATE TABLE IF NOT EXISTS purchases(id INTEGER PRIMARY KEY, item_id INTEGER, name TEXT,
  buy_price INTEGER, bought_at TEXT, sell_price INTEGER, sold_at TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""
def now(): return dt.datetime.now().isoformat(timespec="minutes")

def q(sql, args=()):
    c = sqlite3.connect(FILE, timeout=10)
    try:
        with c: return c.execute(sql, args).fetchall()
    finally: c.close()

def init():
    for s in SCHEMA.split(";"):
        if s.strip(): q(s)
    columns = {row[1] for row in q("PRAGMA table_info(items)")}
    for name in ("market_min", "market_max", "sold_count"):
        if name not in columns:
            q(f"ALTER TABLE items ADD COLUMN {name} INTEGER")

def upsert(server, r):
    def optional_int(value):
        try: return int(value) if value is not None else None
        except (TypeError, ValueError): return None
    q("INSERT INTO items(server,name,category,url,image,market_min,market_max,sold_count) VALUES(?,?,?,?,?,?,?,?) "
      "ON CONFLICT(server,name) DO UPDATE SET category=excluded.category,url=excluded.url,image=excluded.image,"
      "market_min=COALESCE(excluded.market_min,items.market_min),"
      "market_max=COALESCE(excluded.market_max,items.market_max),"
      "sold_count=COALESCE(excluded.sold_count,items.sold_count)",
      (server, r["name"], r.get("category"), r.get("link"), r.get("image"),
       optional_int(r.get("min_price")), optional_int(r.get("max_price")), optional_int(r.get("sold_count"))))
    iid = q("SELECT id FROM items WHERE server=? AND name=?", (server, r["name"]))[0][0]
    q("INSERT OR IGNORE INTO prices VALUES(?,?,?)", (iid, r["price"], r["date"]))

def names(server):
    return dict(q("SELECT id,name FROM items WHERE server=?", (server,)))

def history(iid, days):
    since = (dt.datetime.now()-dt.timedelta(days=days)).isoformat()
    return q("SELECT ts,price FROM prices WHERE item_id=? AND ts>=? ORDER BY ts", (iid, since))

def stats(iid, days):
    p = [x[1] for x in history(iid, days)]
    return (round(sum(p)/len(p)), min(p), len(p)) if p else (0, 0, 0)

def latest_price(iid):
    rows = q("SELECT price FROM prices WHERE item_id=? ORDER BY ts DESC LIMIT 1", (iid,))
    return rows[0][0] if rows else 0

def market_details(iid):
    rows = q("SELECT market_min,market_max,sold_count FROM items WHERE id=?", (iid,))
    return rows[0] if rows else (None, None, None)

def buy(iid, name, price):
    q("INSERT INTO purchases(item_id,name,buy_price,bought_at) VALUES(?,?,?,?)", (iid, name, price, now()))
