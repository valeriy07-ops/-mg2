"""Универсальные Items: категории, фильтры, сопоставимость, сервер Orlando, формат уведомлений."""
import pytest

from helpers import make_engine, run
from sample_data import WIKI_SAMPLE_ORLANDO
from sniper.commands import handle_command
from sniper.db import Database
from sniper.items import ItemService, parse_opts, parse_ref
from sniper.models import Item, Listing, ModelStats, SourceResult
from sniper.sources.wiki import WikiSource, parse_wiki_stats


def L(i, key, price, cat="house", server="Orlando", **kw):
    return Listing(str(i), key, price, server, f"http://l/{i}", category=cat, **kw)


# ---------- сервер ----------
def test_default_server_is_orlando_and_manual_change_persists(tmp_path):
    p = str(tmp_path / "s.db")
    e, db, _ = make_engine(db=Database(p))
    assert e.server == "Orlando" and "по умолчанию" in e.status_text()
    e.set_server("Miami")
    e2, _, _ = make_engine(db=Database(p))
    assert e2.server == "Miami" and "вручную" in e2.status_text()
    e2.reset_server()
    assert e2.server == "Orlando"


def test_server_command():
    e, db, _ = make_engine()
    assert "Orlando" in handle_command(e, "/server")
    handle_command(e, "/server New York")
    assert e.server == "New York"
    assert "Orlando" in handle_command(e, "/server reset")


def test_other_servers_are_dropped_and_not_stored():
    e, db, n = make_engine(SourceResult(listings=[
        L(1, "Дом", 1_000, server="Miami"), L(2, "Дом", 1_000, server=""), L(3, "Дом", 1_000)]))
    db.upsert_item(Item("Дом", 5_000, category="house"))
    run(e.scan_once())
    obs = db._all("SELECT listing_id, server FROM observations")
    assert [(r["listing_id"], r["server"]) for r in obs] == [("3", "Orlando")]
    assert any("другой сервер" in x for x in e.last_errors)


def test_item_specific_server_override():
    e, db, n = make_engine(SourceResult(listings=[L(1, "Дом", 1_000, server="Miami")]))
    db.upsert_item(Item("Дом", 5_000, category="house", server="Miami"))
    assert run(e.scan_once()) == 1 and "Сервер: Miami" in n.sent[0]


# ---------- сервис позиций ----------
def test_parse_ref():
    assert parse_ref("https://wiki.majestic-rp.ru/en/vehicles/car/m7g70") == ("car/m7g70", "car", "vehicles/car/m7g70")
    assert parse_ref("car/m7g70") == ("car/m7g70", "car", "vehicles/car/m7g70")
    assert parse_ref("Дом на холме") == ("Дом на холме", "", "")
    with pytest.raises(ValueError):
        parse_ref("https://wiki.majestic-rp.ru/en/")


def test_item_service_crud_and_validation():
    db = Database(":memory:")
    svc = ItemService(db)
    it = svc.add("Дом на холме", "6m", "5m", category="house", min_discount_pct="20%", min_price="1m",
                 budget="10m", name="Дом на холме")
    assert (it.max_price, it.target_price, it.min_discount_pct, it.min_price, it.budget) == (6_000_000, 5_000_000, 20.0, 1_000_000, 10_000_000)
    assert any(c["key"] == "house" for c in db.list_categories())
    assert svc.update("Дом на холме", max_price="7m").max_price == 7_000_000
    assert not svc.set_enabled("Дом на холме", False).enabled
    with pytest.raises(ValueError):
        svc.add("X", "1m", "2m")                 # цель выше лимита
    with pytest.raises(ValueError):
        svc.add("X")                             # нет лимита
    with pytest.raises(ValueError):
        svc.add("*", "1m")                       # '*' без категории
    with pytest.raises(ValueError):
        svc.add("Y", "1m", bogus=1)
    assert svc.remove("дом на холме") and not svc.remove("дом на холме")


def test_new_category_created_on_the_fly():
    db = Database(":memory:")
    ItemService(db).add("Редкая штука", "1m", category="crypto_miners")
    cats = {c["key"]: c for c in db.list_categories()}
    assert cats["crypto_miners"]["auto"] == 1


def test_parse_opts_errors():
    assert parse_opts(["cat=house", "disc=15", "auto=on"]) == {"category": "house", "min_discount_pct": 15.0, "auto_buy": True}
    with pytest.raises(ValueError):
        parse_opts(["foo=1"])
    with pytest.raises(ValueError):
        parse_opts(["noeq"])


# ---------- универсальный поиск и анализ ----------
def test_deal_message_format_and_cheapest_marker():
    e, db, n = make_engine(SourceResult(listings=[
        L(1, "Дом на холме", 10_000_000), L(2, "Дом на холме", 10_000_000), L(3, "Дом на холме", 10_000_000),
        L(4, "Дом на холме", 5_000_000)]))
    db.upsert_item(Item("Дом на холме", 6_000_000, category="house"))
    assert run(e.scan_once()) == 1
    msg = n.sent[0]
    for line in ("🔥 НАЙДЕНО ВЫГОДНОЕ ПРЕДЛОЖЕНИЕ!", "Категория: Дома и недвижимость", "Объект: Дом на холме",
                 "Цена: 5 000 000", "Средняя цена: 10 000 000", "Медиана: 10 000 000",
                 "Выгода относительно средней цены: 50%", "Сервер: Orlando",
                 "Ссылка на объявление: http://l/4", "Самое дешёвое"):
        assert line in msg, line
    assert run(e.scan_once()) == 0            # повторных уведомлений нет


def test_incomparable_items_are_not_mixed():
    e, db, n = make_engine(SourceResult(listings=[
        L(1, "Дом на холме", 10_000_000), L(2, "Дом на холме", 10_000_000), L(3, "Дом на холме", 10_000_000),
        L(4, "Дом на холме", 5_000_000),
        L(5, "Дом у моря", 60_000_000), L(6, "Дом у моря", 60_000_000), L(7, "Дом у моря", 60_000_000),
        L(8, "Дом у моря", 40_000_000)]))
    db.upsert_item(Item("Дом на холме", 6_000_000, category="house"))
    db.upsert_item(Item("Дом у моря", 45_000_000, category="house"))
    run(e.scan_once())
    refs = {f["model_key"]: f["reference"] for f in db.list_findings()}
    assert refs == {"Дом на холме": 10_000_000, "Дом у моря": 60_000_000}


def test_categories_are_not_mixed_when_both_known():
    e, db, n = make_engine(SourceResult(listings=[L(1, "Zentorno", 1_000, cat="plane")]))
    db.upsert_item(Item("Zentorno", 5_000, category="car"))
    assert run(e.scan_once()) == 0


def test_wildcard_category_watch_finds_cheapest_per_item():
    e, db, n = make_engine(SourceResult(listings=[
        L(1, "A", 100), L(2, "A", 100), L(3, "A", 100), L(4, "A", 40),
        L(5, "B", 9_000), L(6, "B", 9_000), L(7, "B", 9_000), L(8, "B", 8_900)]))
    db.upsert_item(Item("*", 0, category="house", min_discount_pct=30))
    assert run(e.scan_once()) == 1          # только A (−60%); B всего −1%
    assert "Объект: A" in n.sent[0] and "60%" in n.sent[0]


def test_min_discount_and_min_price_filters():
    e, db, n = make_engine(SourceResult(listings=[
        L(1, "A", 1000), L(2, "A", 1000), L(3, "A", 1000), L(4, "A", 900), L(5, "A", 5)]))
    db.upsert_item(Item("A", 2000, category="house", min_discount_pct=20, min_price=50))
    assert run(e.scan_once()) == 0          # 900 — скидка всего 10%, 5 — ниже минимальной цены


def test_not_enough_samples_means_no_discount_judgement():
    e, db, n = make_engine(SourceResult(listings=[L(1, "A", 100), L(2, "A", 50)]))
    db.upsert_item(Item("A", 1000, category="house", min_discount_pct=10))
    assert run(e.scan_once()) == 0          # выборка < 3 — скидку проверить нечем


def test_auto_discovery_of_category_from_feed():
    e, db, n = make_engine(SourceResult(listings=[L(1, "Gadget", 10, cat="gadgets")]))
    db.upsert_item(Item("Gadget", 100))
    run(e.scan_once())
    assert any(c["key"] == "gadgets" for c in db.list_categories())


def test_per_item_budget_and_autobuy_note():
    e, db, n = make_engine(SourceResult(listings=[L(1, "A", 800)]))
    db.upsert_item(Item("A", 1000, category="house", budget=1000, auto_buy=True))
    db.add_purchase("A", 500)
    run(e.scan_once())
    assert "остаток бюджета позиции (500)" in n.sent[0]
    assert "Автопокупка недоступна" in n.sent[0] and not e.autobuy.supported


def test_price_history_and_sorting_by_benefit():
    e, db, n = make_engine(SourceResult(listings=[
        L(1, "A", 100), L(2, "A", 100), L(3, "A", 100), L(4, "A", 80),
        L(5, "B", 100), L(6, "B", 100), L(7, "B", 100), L(8, "B", 50)]))
    db.upsert_item(Item("A", 90, category="house"))
    db.upsert_item(Item("B", 90, category="house"))
    run(e.scan_once())
    benefit = [f["model_key"] for f in db.list_findings(sort="benefit")]
    assert benefit == ["B", "A"]
    assert [f["model_key"] for f in db.list_findings(sort="price")] == ["B", "A"]
    hist = db.price_history("A", "Orlando")
    assert hist and hist[0]["source"] == "объявления" and hist[0]["min"] == 80


# ---------- wiki + Orlando ----------
def test_orlando_wiki_row_with_one_listing_is_unreliable():
    rows = {r.server: r for r in parse_wiki_stats(WIKI_SAMPLE_ORLANDO, "car/artura")}
    assert rows["Orlando"].quantity == 1 and rows["Orlando"].min == 17
    e, db, n = make_engine(SourceResult(stats=[rows["Orlando"]]))
    db.upsert_item(Item("car/artura", 5_000_000, category="car", source_ref="vehicles/car/artura"))
    assert run(e.scan_once()) == 0 and not n.sent    # 1 объявление < min_stats_quantity


def test_wiki_source_uses_orlando_by_default():
    async def getter(url, headers=None, timeout=20):
        assert url == "https://wiki.majestic-rp.ru/en/vehicles/car/artura"
        return WIKI_SAMPLE_ORLANDO
    src = WikiSource("https://wiki.majestic-rp.ru/en/", delay=0, getter=getter)
    e, db, _ = make_engine()
    res = run(src.fetch([Item("car/artura", 1, category="car", source_ref="vehicles/car/artura")], e.server))
    assert res.stats[0].server == "Orlando"


def test_wiki_aggregate_alert_format():
    e, db, n = make_engine(SourceResult(stats=[ModelStats("car/a", "Orlando", 12, 6_000_000, 4_000_000, 9_000_000)]))
    db.upsert_item(Item("car/a", 4_500_000, category="car", source_ref="vehicles/car/a"))
    assert run(e.scan_once()) == 1
    assert "Категория: Автомобили" in n.sent[0] and "агрегированной статистики" in n.sent[0]
    assert "https://wiki.majestic-rp.ru/en/vehicles/car/a" in n.sent[0]


def test_wiki_stats_of_other_server_ignored():
    e, db, n = make_engine(SourceResult(stats=[ModelStats("car/a", "Miami", 12, 6_000_000, 1_000_000, 9_000_000)]))
    db.upsert_item(Item("car/a", 4_500_000, category="car", source_ref="vehicles/car/a"))
    assert run(e.scan_once()) == 0
    assert db.last_stats("car/a", "Miami") is None


# ---------- команды ----------
def test_universal_commands():
    e, db, n = make_engine()
    r = handle_command(e, '/add https://wiki.majestic-rp.ru/en/vehicles/car/m7g70 5m 4m disc=10')
    assert "✅" in r and "категория car" in r
    assert "✅" in handle_command(e, '/add "Дом на холме" 6m cat=house name="Дом на холме"')
    assert "Дом на холме" in handle_command(e, "/items") and "car/m7g70" in handle_command(e, "/models")
    assert "6 000 000" in handle_command(e, "/setmax car/m7g70 6m")
    assert "Обновлено" in handle_command(e, "/set car/m7g70 disc=25 server=Miami")
    assert db.get_item("car/m7g70").server == "Miami"
    assert "выключен" in handle_command(e, "/disable car/m7g70") and not db.get_item("car/m7g70").enabled
    assert "включён" in handle_command(e, "/enable car/m7g70")
    assert "house" in handle_command(e, "/categories")
    handle_command(e, "/addcategory drones Дроны")
    assert "Дроны" in handle_command(e, "/categories")
    assert "пуста" in handle_command(e, "/prices car/m7g70")
    assert "Ошибка" in handle_command(e, "/set car/m7g70 foo=1")


def test_readd_keeps_source_ref_and_category():
    db = Database(":memory:")
    svc = ItemService(db)
    svc.add("Дом", "1m", category="house", source_ref="vehicles/x/y")
    it = svc.add("дом", "2m")            # правка из окна: другой регистр, без категории и ссылки
    assert it.model_key == "Дом" and it.category == "house" and it.source_ref == "vehicles/x/y"
    assert len(db.list_items()) == 1
