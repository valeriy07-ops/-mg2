import sqlite3, datetime as dt
FILE = "perekup.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, server TEXT, name TEXT,
  category TEXT, url TEXT, image TEXT, UNIQUE(server,name));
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

def upsert(server, r):
    q("INSERT INTO items(server,name,category,url,image) VALUES(?,?,?,?,?) "
      "ON CONFLICT(server,name) DO UPDATE SET category=excluded.category,url=excluded.url,image=excluded.image",
      (server, r["name"], r.get("category"), r.get("link"), r.get("image")))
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

def buy(iid, name, price):
    q("INSERT INTO purchases(item_id,name,buy_price,bought_at) VALUES(?,?,?,?)", (iid, name, price, now()))
