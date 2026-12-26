"""Совместимость: БД и конфиг версии 1 открываются новой версией без потери данных."""
import json
import sqlite3
import time

from helpers import make_engine
from sniper.config import load_config
from sniper.db import SCHEMA_V1, SCHEMA_VERSION, Database


def make_v1_db(path):
    c = sqlite3.connect(path)
    c.executescript(SCHEMA_V1)
    c.execute("INSERT INTO watches VALUES('car/m7g70','Ubermacht',5000000,4000000,1)")
    c.execute("INSERT INTO watches VALUES('lambo','',9000000,0,0)")
    c.execute("INSERT INTO settings VALUES('server','New York')")
    c.execute("INSERT INTO settings VALUES('budget','20000000')")
    c.execute("INSERT INTO settings VALUES('alerts_enabled','False')")
    c.execute("INSERT INTO stats_history(ts,server,model_key,quantity,avg,min,max,source) "
              "VALUES(?,?,?,?,?,?,?,?)", (time.time(), "New York", "car/m7g70", 143, 4438888, 1350000, 10500000, "wiki"))
    c.execute("INSERT INTO findings(dedup_key,ts,kind,server,model_key,price,reference,discount_pct,target_hit,url,note)"
              " VALUES('stat:New York:car/m7g70:1350000',?,'stat','New York','car/m7g70',1350000,4438888,69.6,1,'u','n')",
              (time.time(),))
    c.execute("INSERT INTO purchases(ts,model_key,price,note) VALUES(?,?,?,?)", (time.time(), "car/m7g70", 4000000, ""))
    c.commit()
    c.close()


def test_v1_database_is_migrated_without_data_loss(tmp_path):
    p = str(tmp_path / "old.db")
    make_v1_db(p)
    db = Database(p)
    assert db.schema_version() == SCHEMA_VERSION == 2
    assert (tmp_path / "old.db.v1.bak").exists()                       # резервная копия
    it = db.get_item("car/m7g70")
    assert (it.max_price, it.target_price, it.name, it.enabled) == (5_000_000, 4_000_000, "Ubermacht", True)
    assert it.category == "car" and it.source_ref == "vehicles/car/m7g70"
    assert it.wiki_slug == "vehicles/car/m7g70" and it.server == "" and it.min_discount_pct == 0
    lam = db.get_item("lambo")
    assert lam.category == "" and not lam.enabled and lam.wiki_slug is None
    st = db.last_stats("car/m7g70", "New York")
    assert st and st.quantity == 143 and st.category == "car"
    assert not db.add_finding("stat:New York:car/m7g70:1350000", "stat", "s", "m", 1, None, None, False)  # дедуп сохранился
    assert db.list_findings()[0]["category"] == "car"
    assert db.total_spent() == 4_000_000 and db.list_purchases()[0]["category"] == "car"
    assert db.get_setting("budget") == "20000000"
    assert any(c["key"] == "car" for c in db.list_categories())


def test_migration_is_idempotent_and_keeps_first_backup(tmp_path):
    p = str(tmp_path / "old.db")
    make_v1_db(p)
    Database(p).upsert_item(__import__("sniper.models", fromlist=["Item"]).Item("new", 10, category="house"))
    bak_size = (tmp_path / "old.db.v1.bak").stat().st_size
    db2 = Database(p)
    assert db2.get_item("new") and db2.get_item("car/m7g70")
    assert (tmp_path / "old.db.v1.bak").stat().st_size == bak_size   # резервная копия не перезаписана


def test_old_settings_kept_but_server_is_orlando(tmp_path):
    p = str(tmp_path / "old.db")
    make_v1_db(p)
    e, db, _ = make_engine(db=Database(p))
    assert e.server == "Orlando"                    # старый 'server' = New York не навязывается
    assert e.budget == 20_000_000 and not e.alerts_enabled   # прочие настройки сохранены
    assert db.get_setting("server") == "New York"   # старое значение не удалено


def test_fresh_database_has_no_backup_and_seeded_categories(tmp_path):
    p = str(tmp_path / "new.db")
    db = Database(p)
    assert not (tmp_path / "new.db.v1.bak").exists()
    keys = {c["key"] for c in db.list_categories()}
    assert {"car", "moto", "heli", "plane", "boat", "house", "business", "weapon", "clothing", "item", "other"} <= keys


def test_old_config_file_is_compatible(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({
        "server": "New York", "scan_interval_sec": 5, "budget": 1000,
        "telegram": {"token": "T", "allowed_chat_ids": [1]},
        "sources": {"wiki": {"enabled": True, "base_url": "https://wiki.majestic-rp.ru/en/vehicles/"},
                    "feed": {"enabled": False, "fields": {"id": "id", "model": "model", "price": "price",
                                                           "server": "server", "url": "url", "available": "available"}}},
        "analysis": {"history_days": 7, "suspicious_ratio": 0.25, "min_discount_pct": 0}}), encoding="utf-8")
    cfg = load_config(p)
    assert cfg["default_server"] == "Orlando"
    assert cfg["sources"]["wiki"]["base_url"] == "https://wiki.majestic-rp.ru/en/"   # 'vehicles/' убран
    assert cfg["telegram"]["token"] == "T" and cfg["budget"] == 1000 and cfg["scan_interval_sec"] == 30
    assert cfg["sources"]["feed"]["fields"]["category"] == "category"            # новые поля подмешаны
    assert cfg["analysis"]["min_samples"] == 3


def test_migrated_wiki_item_builds_the_same_url_as_before(tmp_path):
    from sniper.sources.wiki import WikiSource
    p = str(tmp_path / "old.db")
    make_v1_db(p)
    urls = []

    async def getter(url, headers=None, timeout=20):
        urls.append(url)
        return ""
    import asyncio
    asyncio.run(WikiSource("https://wiki.majestic-rp.ru/en/", delay=0, getter=getter).fetch(
        Database(p).list_items(only_enabled=True), "Orlando"))
    assert urls == ["https://wiki.majestic-rp.ru/en/vehicles/car/m7g70"]   # как в версии 1
