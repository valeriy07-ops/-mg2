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
    upsert_many(server, [r])

def upsert_many(server, rows):
    rows = list(rows)
    if not rows: return
    def optional_int(value):
        try: return int(value) if value is not None else None
        except (TypeError, ValueError): return None
    c = sqlite3.connect(FILE, timeout=10)
    try:
        with c:
            for r in rows:
                c.execute(
                    "INSERT INTO items(server,name,category,url,image,market_min,market_max,sold_count) "
                    "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(server,name) DO UPDATE SET "
                    "category=excluded.category,url=excluded.url,image=COALESCE(excluded.image,items.image),"
                    "market_min=COALESCE(excluded.market_min,items.market_min),"
                    "market_max=COALESCE(excluded.market_max,items.market_max),"
                    "sold_count=COALESCE(excluded.sold_count,items.sold_count)",
                    (server, r["name"], r.get("category"), r.get("link"), r.get("image"),
                     optional_int(r.get("min_price")), optional_int(r.get("max_price")),
                     optional_int(r.get("sold_count"))))
                iid = c.execute(
                    "SELECT id FROM items WHERE server=? AND name=?", (server, r["name"])
                ).fetchone()[0]
                c.execute("INSERT OR IGNORE INTO prices VALUES(?,?,?)", (iid, r["price"], r["date"]))
    finally:
        c.close()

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

def get_meta(key):
    rows = q("SELECT value FROM meta WHERE key=?", (key,))
    return rows[0][0] if rows else None

def set_meta(key, value):
    q("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
      (key, value))

def catalog_rows(server, days):
    now = dt.datetime.now()
    since = (now-dt.timedelta(days=days)).isoformat()
    week_since = (now-dt.timedelta(days=7)).isoformat()
    return q(
        "SELECT i.id,i.name,i.category,ROUND(AVG(p.price)),MIN(p.price),COUNT(p.price),"
        "ROUND(AVG(CASE WHEN p.ts>=? THEN p.price END)),"
        "(SELECT p2.price FROM prices p2 WHERE p2.item_id=i.id ORDER BY p2.ts DESC LIMIT 1),"
        "i.market_min,i.market_max,i.sold_count "
        "FROM items i LEFT JOIN prices p ON p.item_id=i.id AND p.ts>=? "
        "WHERE i.server=? GROUP BY i.id ORDER BY i.name",
        (week_since, since, server))

def buy(iid, name, price):
    q("INSERT INTO purchases(item_id,name,buy_price,bought_at) VALUES(?,?,?,?)", (iid, name, price, now()))
