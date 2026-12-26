import asyncio
import json

import pytest

from sample_data import WIKI_SAMPLE
from sniper import analysis
from sniper.commands import handle_command
from sniper.config import load_config
from sniper.db import Database
from sniper.engine import Engine
from sniper.http import BlockedError
from sniper.models import Listing, ModelStats, SourceResult, Watch
from sniper.notifier import TelegramNotifier
from sniper.sources.feed import FeedSource, parse_feed
from sniper.sources.wiki import WikiSource, parse_wiki_stats
from sniper.telegram_bot import TelegramBot


class FakeNotifier:
    def __init__(self):
        self.sent = []

    async def send(self, text):
        self.sent.append(text)


class FakeSource:
    name = "fake"

    def __init__(self, result):
        self.result = result

    async def fetch(self, watches, server):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def make_engine(result=None, **over):
    cfg = load_config("/nonexistent.json")
    cfg.update(over)
    db = Database(":memory:")
    n = FakeNotifier()
    e = Engine(cfg, db, [FakeSource(result or SourceResult())], n)
    return e, db, n


def run(coro):
    return asyncio.run(coro)


# ---------- analysis ----------
def test_parse_price():
    assert analysis.parse_price("5 000 000") == 5_000_000
    assert analysis.parse_price("4.5kk") == 4_500_000
    assert analysis.parse_price("800k") == 800_000
    assert analysis.parse_price("$9m") == 9_000_000
    with pytest.raises(ValueError):
        analysis.parse_price("abc")


def test_example_from_spec():
    # Lamborghini: рынок 15 млн, объявление 8 млн, цель 9 млн
    w = Watch("lambo", 10_000_000, 9_000_000)
    v = analysis.evaluate_price(8_000_000, w, 15_000_000)
    assert v.ok and v.target_hit and v.discount_pct == 46.7


def test_rejections():
    w = Watch("x", 5_000_000)
    assert not analysis.evaluate_price(6_000_000, w, 8_000_000).ok          # выше лимита
    assert not analysis.evaluate_price(100, w, 8_000_000).ok                 # подозрительно низкая
    assert not analysis.evaluate_price(-5, w, None).ok                       # некорректная
    assert not analysis.evaluate_price(4_000_000, w, 8_000_000, available=False).ok


def test_reference_from_history():
    h = [ModelStats("m", "s", 1, 100, 50, 150), ModelStats("m", "s", 1, 300, 50, 150)]
    assert analysis.reference_price(h, None) == 200


# ---------- wiki parser ----------
def test_wiki_parser():
    rows = {r.server: r for r in parse_wiki_stats(WIKI_SAMPLE, "car/m7g70")}
    assert set(rows) == {"New York", "Detroit", "Chicago", "Portland", "Berlin"}
    ny = rows["New York"]
    assert (ny.quantity, ny.avg, ny.min, ny.max) == (143, 4_438_888, 1_350_000, 10_500_000)
    assert rows["Portland"].quantity == 1


def test_wiki_parser_html_and_missing():
    html = "<html><body><p>" + WIKI_SAMPLE.replace("\n", "<br>") + "</p></body></html>"
    assert len(parse_wiki_stats(html, "k")) == 5
    assert parse_wiki_stats("<html>nothing</html>", "k") == []


def test_wiki_source_server_filter():
    async def getter(url, headers=None, timeout=20):
        assert url.endswith("car/m7g70")
        return WIKI_SAMPLE
    src = WikiSource("https://x/", delay=0, getter=getter)
    res = run(src.fetch([Watch("car/m7g70", 5_000_000)], "Detroit"))
    assert res.stats[0].min == 2_700_000
    res = run(src.fetch([Watch("car/m7g70", 5_000_000)], "Mars"))
    assert res.errors and not res.stats


# ---------- feed ----------
def test_feed_parse_and_filter(tmp_path):
    f = tmp_path / "feed.json"
    f.write_text(json.dumps({"data": {"items": [
        {"id": 1, "model": "Lambo", "price": "8 000 000", "server": "Orlando", "url": "http://a"},
        {"id": 2, "model": "Lambo", "price": "oops"},
        {"id": 3, "model": "Other", "price": 1},
    ]}}))
    cfg = {"file": str(f), "items_path": "data.items",
           "fields": {"id": "id", "model": "model", "price": "price", "server": "server",
                      "url": "url", "available": "available"}}
    res = run(FeedSource(cfg).fetch([Watch("lambo", 9_000_000)], "Orlando"))
    assert [l.id for l in res.listings] == ["1", "3"] and len(res.errors) == 1  # фильтрует движок
    assert parse_feed({}, cfg)[1]  # неверный items_path -> ошибка, а не падение


# ---------- db ----------
def test_db_settings_watches_dedup():
    db = Database(":memory:")
    db.set_setting("budget", 5)
    db.set_setting("budget", 7)
    assert db.get_setting("budget") == "7"
    db.upsert_watch(Watch("a", 10, 5))
    db.upsert_watch(Watch("a", 20, 5))
    assert db.list_watches()[0].max_price == 20
    assert db.remove_watch("a") and not db.remove_watch("a")
    assert db.add_finding("k", "listing", "s", "m", 1, None, None, False)
    assert not db.add_finding("k", "listing", "s", "m", 1, None, None, False)


def test_db_persists_to_file(tmp_path):
    p = str(tmp_path / "t.db")
    Database(p).upsert_watch(Watch("a", 10))
    assert Database(p).list_watches()[0].model_key == "a"


# ---------- engine ----------
def listing(i, price, **kw):
    return Listing(str(i), "lambo", price, "Orlando", f"http://l/{i}", **kw)


def test_engine_alerts_once_and_dedups():
    e, db, n = make_engine(SourceResult(listings=[listing(1, 8_000_000)]))
    db.upsert_watch(Watch("lambo", 9_000_000, 8_500_000))
    assert run(e.scan_once()) == 1
    assert run(e.scan_once()) == 0                 # то же объявление — повторно не оповещаем
    assert "Желаемая цена достигнута" in n.sent[0] and "http://l/1" in n.sent[0]


def test_engine_price_drop_realerts():
    src = FakeSource(SourceResult(listings=[listing(1, 8_000_000)]))
    e, db, n = make_engine()
    e.sources = [src]
    db.upsert_watch(Watch("lambo", 9_000_000))
    run(e.scan_once())
    src.result = SourceResult(listings=[listing(1, 7_000_000)])
    assert run(e.scan_once()) == 1


def test_engine_filters_unavailable_and_suspicious():
    e, db, n = make_engine(SourceResult(listings=[listing(1, 8_000_000, available=False),
                                                  listing(2, 10_000)]))
    db.upsert_watch(Watch("lambo", 9_000_000))
    db.add_stats(ModelStats("lambo", "Orlando", 10, 15_000_000, 8_000_000, 20_000_000))
    assert run(e.scan_once()) == 0


def test_engine_session_cap_and_kill_switch():
    e, db, n = make_engine(SourceResult(listings=[listing(i, 8_000_000 + i) for i in range(5)]),
                           max_alerts_per_session=2)
    db.upsert_watch(Watch("lambo", 9_000_000))
    assert run(e.scan_once()) == 2
    assert sum("лимит оповещений" in s for s in n.sent) == 1
    e2, db2, n2 = make_engine(SourceResult(listings=[listing(1, 8_000_000)]))
    db2.upsert_watch(Watch("lambo", 9_000_000))
    e2.emergency_stop()
    assert run(e2.scan_once()) == 0 and not n2.sent


def test_engine_budget_warning():
    e, db, n = make_engine(SourceResult(listings=[listing(1, 8_000_000)]))
    db.upsert_watch(Watch("lambo", 9_000_000))
    e.set_budget(10_000_000)
    db.add_purchase("x", 5_000_000)
    run(e.scan_once())
    assert "остаток общего бюджета" in n.sent[0]


def test_engine_stats_signal_only_on_drop():
    src = FakeSource(SourceResult(stats=[ModelStats("car/a", "Orlando", 5, 6_000_000, 4_000_000, 9_000_000)]))
    e, db, n = make_engine()
    e.sources = [src]
    db.upsert_watch(Watch("car/a", 4_500_000))
    assert run(e.scan_once()) == 1
    assert run(e.scan_once()) == 0                  # минимум не снизился
    src.result = SourceResult(stats=[ModelStats("car/a", "Orlando", 5, 6_000_000, 3_900_000, 9_000_000)])
    assert run(e.scan_once()) == 1


def test_supervisor_survives_errors_and_blocking():
    e, db, n = make_engine(BlockedError(403, "forbidden"), scan_interval_sec=0)
    db.upsert_watch(Watch("lambo", 9_000_000))

    async def go():
        t = asyncio.create_task(e.run_forever())
        await asyncio.sleep(0.2)
        e.request_shutdown()
        await asyncio.wait_for(t, 3)
    run(go())
    assert any("ограничил доступ" in s for s in n.sent)   # сообщили, обхода нет


# ---------- commands / telegram ----------
def test_commands_flow():
    e, db, n = make_engine()
    assert "✅" in handle_command(e, "/add car/m7g70 5m 4m")
    assert "car/m7g70" in handle_command(e, "/models")
    assert "не может быть выше" in handle_command(e, "/add car/x 1m 2m")
    assert "Ошибка" in handle_command(e, "/add car/x zzz")
    handle_command(e, "/budget 10m")
    assert e.budget == 10_000_000
    handle_command(e, "/bought car/m7g70 4m")
    assert e.remaining_budget() == 6_000_000
    assert "car/m7g70" in handle_command(e, "/history")
    handle_command(e, "/autobuy_off")
    assert not e.alerts_enabled
    handle_command(e, "/autobuy_on")
    assert e.alerts_enabled
    assert "Остановлено" in handle_command(e, "/stop")
    assert e.paused and not e.alerts_enabled
    handle_command(e, "/start")
    assert not e.paused and e.alerts_enabled
    assert "Удалено" in handle_command(e, "/remove car/m7g70")
    assert "работает" in handle_command(e, "/status")
    assert "Неизвестная" in handle_command(e, "/wat")


def test_telegram_whitelist():
    e, db, n = make_engine()
    calls = []

    def poster(url, payload, timeout):
        calls.append((url, payload))
        return {"ok": True}
    bot = TelegramBot("TOKEN", [111], e, poster=poster)
    run(bot.process_updates([
        {"update_id": 1, "message": {"chat": {"id": 999}, "text": "/stop"}},   # чужой
        {"update_id": 2, "message": {"chat": {"id": 111}, "text": "/status"}},
    ]))
    assert not e.paused                      # чужая команда проигнорирована
    assert len(calls) == 1 and calls[0][1]["chat_id"] == 111 and bot.offset == 3
    assert "botTOKEN/sendMessage" in calls[0][0]


def test_telegram_notifier():
    calls = []
    t = TelegramNotifier("T", [1, 2], poster=lambda u, p, to: calls.append(p) or {})
    run(t.send("hi"))
    assert [c["chat_id"] for c in calls] == [1, 2]
