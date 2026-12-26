import sqlite3, datetime as dt
FILE = "perekup.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, server TEXT, name TEXT, identity_key TEXT NOT NULL,
  category TEXT, url TEXT, image TEXT, market_min INTEGER, market_max INTEGER,
  sold_count INTEGER, UNIQUE(server,identity_key));
CREATE TABLE IF NOT EXISTS prices(item_id INTEGER REFERENCES items(id), price INTEGER,
  ts TEXT, snapshot_day TEXT NOT NULL, UNIQUE(item_id,snapshot_day));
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

def _unique_indexes(conn, table):
    indexes = []
    for index in conn.execute(f"PRAGMA index_list({table})"):
        if index[2]:
            indexes.append(tuple(
                column[2] for column in conn.execute(f"PRAGMA index_info({index[1]})")
            ))
    return indexes

def _migrate_items(conn):
    columns = {row[1] for row in conn.execute("PRAGMA table_info(items)")}
    unique_indexes = _unique_indexes(conn, "items")
    if "identity_key" in columns and ("server", "name") not in unique_indexes:
        return

    conn.execute(
        "CREATE TABLE items_new(id INTEGER PRIMARY KEY, server TEXT, name TEXT, "
        "identity_key TEXT NOT NULL, category TEXT, url TEXT, image TEXT, "
        "market_min INTEGER, market_max INTEGER, sold_count INTEGER, "
        "UNIQUE(server,identity_key))"
    )
    identity = (
        "COALESCE(identity_key,'name:' || name,'name:')"
        if "identity_key" in columns else "COALESCE('name:' || name,'name:')"
    )
    conn.execute(
        "INSERT INTO items_new(id,server,name,identity_key,category,url,image,market_min,market_max,sold_count) "
        f"SELECT id,server,name,{identity},category,url,image,market_min,market_max,sold_count FROM items"
    )
    conn.execute("DROP TABLE items")
    conn.execute("ALTER TABLE items_new RENAME TO items")

def _migrate_prices(conn):
    columns = {row[1] for row in conn.execute("PRAGMA table_info(prices)")}
    unique_indexes = _unique_indexes(conn, "prices")
    if ("snapshot_day" in columns and ("item_id", "snapshot_day") in unique_indexes
            and ("item_id", "ts", "price") not in unique_indexes):
        return

    conn.execute(
        "CREATE TABLE prices_new(item_id INTEGER REFERENCES items(id), price INTEGER, "
        "ts TEXT, snapshot_day TEXT NOT NULL, UNIQUE(item_id,snapshot_day))"
    )
    day = "COALESCE(p.snapshot_day,substr(p.ts,1,10),'')" if "snapshot_day" in columns else "COALESCE(substr(p.ts,1,10),'')"
    newer_day = (
        "COALESCE(newer.snapshot_day,substr(newer.ts,1,10),'')"
        if "snapshot_day" in columns else "COALESCE(substr(newer.ts,1,10),'')"
    )
    conn.execute(
        "INSERT INTO prices_new(item_id,price,ts,snapshot_day) "
        f"SELECT p.item_id,p.price,p.ts,{day} FROM prices p "
        "WHERE NOT EXISTS (SELECT 1 FROM prices newer WHERE newer.item_id=p.item_id "
        f"AND {newer_day}={day} "
        "AND (newer.ts>p.ts OR (newer.ts=p.ts AND newer.rowid>p.rowid)))"
    )
    conn.execute("DROP TABLE prices")
    conn.execute("ALTER TABLE prices_new RENAME TO prices")

def init():
    conn = sqlite3.connect(FILE, timeout=10)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        with conn:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    conn.execute(statement)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(items)")}
            for name in ("market_min", "market_max", "sold_count"):
                if name not in columns:
                    conn.execute(f"ALTER TABLE items ADD COLUMN {name} INTEGER")
            _migrate_items(conn)
            _migrate_prices(conn)
    finally:
        conn.close()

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
                identity_key = r.get("_identity_key") or f"name:{r['name']}"
                c.execute(
                    "INSERT INTO items(server,name,identity_key,category,url,image,market_min,market_max,sold_count) "
                    "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(server,identity_key) DO UPDATE SET "
                    "name=excluded.name,category=excluded.category,url=excluded.url,"
                    "image=COALESCE(excluded.image,items.image),"
                    "market_min=COALESCE(excluded.market_min,items.market_min),"
                    "market_max=COALESCE(excluded.market_max,items.market_max),"
                    "sold_count=COALESCE(excluded.sold_count,items.sold_count)",
                    (server, r["name"], identity_key, r.get("category"), r.get("link"), r.get("image"),
                     optional_int(r.get("min_price")), optional_int(r.get("max_price")),
                     optional_int(r.get("sold_count"))))
                iid = c.execute(
                    "SELECT id FROM items WHERE server=? AND identity_key=?", (server, identity_key)
                ).fetchone()[0]
                ts = str(r["date"])
                c.execute(
                    "INSERT INTO prices(item_id,price,ts,snapshot_day) VALUES(?,?,?,?) "
                    "ON CONFLICT(item_id,snapshot_day) DO UPDATE SET price=excluded.price,ts=excluded.ts",
                    (iid, r["price"], ts, ts[:10]))
    finally:
        c.close()

def names(server):
    return dict(q("SELECT id,name FROM items WHERE server=? ORDER BY name,identity_key", (server,)))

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

def confidence_label(sold_count):
    return " — мало данных" if sold_count is not None and sold_count <= 2 else ""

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
        "WHERE i.server=? GROUP BY i.id ORDER BY i.name,i.identity_key",
        (week_since, since, server))

def buy(iid, name, price):
    q("INSERT INTO purchases(item_id,name,buy_price,bought_at) VALUES(?,?,?,?)", (iid, name, price, now()))
