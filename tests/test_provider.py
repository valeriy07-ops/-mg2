import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

import db
import provider


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "server": "Memphis",
            "source": {
                "mode": "json",
                "url": "https://catalog.example/items?server={server}",
                "items_path": "items",
                "fields": {
                    "name": "name",
                    "price": "price",
                    "date": "date",
                    "server": "server",
                    "link": "url",
                },
                "row": ".item",
                "selectors": {"name": ".name", "price": ".price"},
            },
        }

    @patch("provider.db.upsert_many")
    @patch("provider.requests.get")
    def test_refresh_imports_json_for_selected_server(self, get, upsert_many):
        get.return_value = Mock(
            status_code=200,
            text=json.dumps({"items": [
                {"name": "Jacket", "price": "$1 250", "server": "Memphis", "url": "/jacket"},
                {"name": "Other", "price": "100", "server": "Other"},
            ]}),
        )

        message = provider.refresh(self.config)

        self.assertIn("записей: 1", message)
        get.assert_called_once_with(
            "https://catalog.example/items?server=Memphis",
            timeout=20,
            headers={"User-Agent": "Perekup/0.1"},
        )
        row = upsert_many.call_args.args[1][0]
        self.assertEqual((row["name"], row["price"]), ("Jacket", 1250))
        self.assertEqual(row["link"], "https://catalog.example/jacket")

    @patch("provider.db.upsert_many")
    @patch("provider.requests.get")
    @patch("provider.db.now", return_value="2026-01-02T12:30")
    def test_refresh_uses_observation_time_not_source_date(self, now, get, upsert_many):
        get.return_value = Mock(
            status_code=200,
            text=json.dumps({"items": [
                {"name": "Jacket", "price": 1250, "date": "2020-01-01T00:00"},
            ]}),
        )

        provider.refresh(self.config)

        self.assertEqual(upsert_many.call_args.args[1][0]["date"], "2026-01-02T12:30")
        now.assert_called_once_with()

    @patch("provider.db.upsert_many")
    @patch("provider.requests.get")
    def test_refresh_imports_ordinary_html(self, get, upsert_many):
        self.config["source"].update(
            mode="html",
            row=".item",
            selectors={"name": ".name", "price": ".price"},
        )
        get.return_value = Mock(
            status_code=200,
            text='<div class="item"><span class="name">Jacket</span><span class="price">$1,250</span></div>',
        )

        provider.refresh(self.config)

        row = upsert_many.call_args.args[1][0]
        self.assertEqual(row["name"], "Jacket")
        self.assertEqual(row["price"], 1250)

    @patch("provider.wiki_images.load_catalog", return_value=(
        {(0, 1, 2214, 0, 0): "https://cdn.majestic-files.net/public/master/static/clothesImages/item.webp"},
        None,
    ))
    @patch("provider.db.upsert_many")
    @patch("provider._get")
    def test_majestic_preset_reads_embedded_clothes_statistics(self, get, upsert_many, load_catalog):
        self.config.update(server="RU1")
        self.config["source"] = {
            "mode": "majestic",
            "url": provider.MAJESTIC_URL_TEMPLATE,
        }
        payload = {
            "serverId": "RU1",
            "section": "clothes",
            "data": {
                "serverId": "RU1",
                "serverName": "New York",
                "clothesStatistics": [
                    {
                        "itemName": 'Куртка } "Тест"',
                        "averagePrice": 7700,
                        "minPrice": 50,
                        "maxPrice": 70000,
                        "soldCount": 127,
                        "component": 1,
                        "drawable": 2214,
                        "texture": 0,
                        "gender": 0,
                        "isProp": 0,
                    }
                ],
            },
        }
        get.return_value = f"<html><script>window.__DATA__={json.dumps(payload, ensure_ascii=False)};</script></html>"

        message = provider.refresh(self.config)

        self.assertIn("записей: 1", message)
        self.assertIn("каталог HTTP/разбор:", message)
        self.assertIn("Wiki-фото индекс:", message)
        self.assertIn("ID фото: 1/1", message)
        get.assert_called_once_with("https://majestic.market/RU1/clothes")
        row = upsert_many.call_args.args[1][0]
        self.assertEqual(row["name"], 'Куртка } "Тест"')
        self.assertEqual(row["price"], 7700)
        self.assertEqual((row["min_price"], row["max_price"], row["sold_count"]), (50, 70000, 127))
        self.assertEqual(row["image"], "https://cdn.majestic-files.net/public/master/static/clothesImages/item.webp")
        self.assertIn("drawable=2214", row["category"])

    @patch("provider._get")
    def test_majestic_server_must_match_bootstrap(self, get):
        self.config.update(server="RU2")
        self.config["source"] = {"mode": "majestic", "url": provider.MAJESTIC_URL_TEMPLATE}
        payload = {
            "serverId": "RU1",
            "data": {"serverId": "RU1", "clothesStatistics": []},
        }
        get.return_value = f"<script>window.__DATA__={json.dumps(payload)};</script>"

        with self.assertRaisesRegex(provider.UnsupportedPageError, "RU2"):
            provider.refresh(self.config)

    @patch("provider.wiki_images.load_catalog", return_value=({}, None))
    @patch("provider.db.upsert_many")
    @patch("provider._get")
    def test_majestic_separates_same_name_variants_and_merges_duplicate_identifiers(self, get, upsert_many, load_catalog):
        self.config.update(server="RU1")
        self.config["source"] = {
            "mode": "majestic",
            "url": provider.MAJESTIC_URL_TEMPLATE,
        }
        payload = {
            "serverId": "RU1",
            "data": {
                "serverId": "RU1",
                "clothesStatistics": [
                    {"itemName": "Jacket", "averagePrice": 100, "minPrice": 50,
                     "maxPrice": 120, "soldCount": 1, "gender": 0, "component": 1,
                     "drawable": 10, "texture": 0, "isProp": 0},
                    {"itemName": "Jacket", "averagePrice": 300, "minPrice": 200,
                     "maxPrice": 500, "soldCount": 3, "gender": 0, "component": 1,
                     "drawable": 10, "texture": 0, "isProp": 0},
                    {"itemName": "Jacket", "averagePrice": 700, "minPrice": 600,
                     "maxPrice": 800, "soldCount": 5, "gender": 1, "component": 1,
                     "drawable": 10, "texture": 0, "isProp": 0},
                ],
            },
        }
        get.return_value = f"<script>window.__DATA__={json.dumps(payload)};</script>"

        provider.refresh(self.config)

        rows = upsert_many.call_args.args[1]
        self.assertEqual(len(rows), 2)
        male = next(row for row in rows if "gender=0" in row["category"])
        female = next(row for row in rows if "gender=1" in row["category"])
        self.assertEqual((male["price"], male["min_price"], male["max_price"]), (250, 50, 500))
        self.assertEqual(male["sold_count"], 4)
        self.assertEqual(female["price"], 700)
        self.assertNotEqual(male["_identity_key"], female["_identity_key"])

    @patch("provider.wiki_images.load_catalog", return_value=({}, None))
    @patch("provider.db.upsert_many")
    @patch("provider._get")
    def test_majestic_identity_includes_every_available_clothing_identifier(self, get, upsert_many, load_catalog):
        self.config.update(server="RU1")
        self.config["source"] = {"mode": "majestic", "url": provider.MAJESTIC_URL_TEMPLATE}
        base = {
            "itemName": "Jacket", "averagePrice": 100, "gender": 0, "component": 0,
            "drawable": 0, "texture": 0, "isProp": 0,
        }
        items = [base]
        for key in provider.wiki_images.IDENTIFIER_FIELDS:
            variant = dict(base)
            variant[key] = 1
            items.append(variant)
        payload = {
            "serverId": "RU1",
            "data": {"serverId": "RU1", "clothesStatistics": items},
        }
        get.return_value = f"<script>window.__DATA__={json.dumps(payload)};</script>"

        provider.refresh(self.config)

        rows = upsert_many.call_args.args[1]
        self.assertEqual(len(rows), len(provider.wiki_images.IDENTIFIER_FIELDS) + 1)
        self.assertEqual(len({row["_identity_key"] for row in rows}), len(rows))

    @patch("provider.wiki_images.load_catalog", return_value=({}, None))
    @patch("provider.db.upsert_many")
    @patch("provider._get")
    def test_majestic_builds_the_last_supported_server_route(self, get, upsert_many, load_catalog):
        self.config.update(server="RU19")
        self.config["source"] = {"mode": "majestic", "url": provider.MAJESTIC_URL_TEMPLATE}
        payload = {
            "serverId": "RU19",
            "data": {
                "serverId": "RU19",
                "serverName": "Test server",
                "clothesStatistics": [{"itemName": "Coat", "averagePrice": 20}],
            },
        }
        get.return_value = f"<script>window.__DATA__={json.dumps(payload)};</script>"

        provider.refresh(self.config)

        get.assert_called_once_with("https://majestic.market/RU19/clothes")
        upsert_many.assert_called_once()

    @patch("provider._get")
    def test_majestic_rejects_unknown_server_route(self, get):
        self.config.update(server="RU20")
        self.config["source"] = {"mode": "majestic", "url": provider.MAJESTIC_URL_TEMPLATE}

        with self.assertRaisesRegex(provider.UnsupportedPageError, "RU1–RU19"):
            provider.refresh(self.config)


    @patch("provider.requests.get")
    def test_challenge_page_is_reported_without_browser_automation(self, get):
        get.return_value = Mock(status_code=200, text="<title>Checking your browser</title>")

        with self.assertRaises(provider.VerificationRequiredError):
            provider.refresh(self.config)

    @patch("provider.requests.get")
    def test_access_restriction_status_is_reported_as_verification(self, get):
        get.return_value = Mock(status_code=401, text="Unauthorized")

        with self.assertRaises(provider.VerificationRequiredError):
            provider.refresh(self.config)

    @patch("provider.requests.get", side_effect=requests.exceptions.ConnectionError("offline"))
    def test_network_failure_has_a_distinct_error(self, _get):
        with self.assertRaisesRegex(provider.CatalogNetworkError, "Сетевая ошибка"):
            provider.refresh(self.config)

    @patch("provider.requests.get")
    def test_invalid_json_is_reported_as_unsupported_format(self, get):
        get.return_value = Mock(status_code=200, text="<html>not JSON</html>")

        with self.assertRaisesRegex(provider.UnsupportedPageError, "корректным JSON"):
            provider.refresh(self.config)

    @patch("provider.requests.get")
    def test_html_without_matching_rows_is_reported_as_unsupported(self, get):
        self.config["source"]["mode"] = "html"
        get.return_value = Mock(status_code=200, text="<html><body>No catalog here</body></html>")

        with self.assertRaisesRegex(provider.UnsupportedPageError, "Не найдены товары"):
            provider.refresh(self.config)

    def test_price_history_is_separated_by_server(self):
        original_file = db.FILE
        with tempfile.TemporaryDirectory() as tmp:
            db.FILE = os.path.join(tmp, "prices.db")
            try:
                db.init()
                db.upsert("Memphis", {"name": "Jacket", "price": 100, "date": "2026-01-01T00:00",
                                      "min_price": 50, "max_price": 250, "sold_count": 7})
                db.upsert("Oasis", {"name": "Jacket", "price": 200, "date": "2026-01-01T00:00"})
                memphis_id = db.names("Memphis")
                oasis_id = db.names("Oasis")

                self.assertNotEqual(next(iter(memphis_id)), next(iter(oasis_id)))
                self.assertEqual(db.stats(next(iter(memphis_id)), 10000)[0], 100)
                self.assertEqual(db.stats(next(iter(oasis_id)), 10000)[0], 200)
                self.assertEqual(db.market_details(next(iter(memphis_id))), (50, 250, 7))
                self.assertEqual(db.latest_price(next(iter(memphis_id))), 100)
            finally:
                db.FILE = original_file

    def test_init_adds_market_statistics_to_an_existing_database(self):
        original_file = db.FILE
        with tempfile.TemporaryDirectory() as tmp:
            db.FILE = os.path.join(tmp, "existing.db")
            try:
                connection = sqlite3.connect(db.FILE)
                try:
                    connection.execute(
                        "CREATE TABLE items(id INTEGER PRIMARY KEY, server TEXT, name TEXT, "
                        "category TEXT, url TEXT, image TEXT, UNIQUE(server,name))"
                    )
                finally:
                    connection.close()
                db.init()

                columns = {row[1] for row in db.q("PRAGMA table_info(items)")}
                self.assertTrue({"market_min", "market_max", "sold_count"}.issubset(columns))
            finally:
                db.FILE = original_file

    def test_init_migrates_legacy_history_to_one_latest_snapshot_per_day(self):
        original_file = db.FILE
        with tempfile.TemporaryDirectory() as tmp:
            db.FILE = os.path.join(tmp, "legacy.db")
            try:
                connection = sqlite3.connect(db.FILE)
                try:
                    connection.executescript(
                        "CREATE TABLE items(id INTEGER PRIMARY KEY, server TEXT, name TEXT, "
                        "category TEXT, url TEXT, image TEXT, UNIQUE(server,name));"
                        "CREATE TABLE prices(item_id INTEGER REFERENCES items(id), price INTEGER, "
                        "ts TEXT, UNIQUE(item_id,ts,price));"
                        "CREATE TABLE purchases(id INTEGER PRIMARY KEY, item_id INTEGER, name TEXT, "
                        "buy_price INTEGER, bought_at TEXT, sell_price INTEGER, sold_at TEXT);"
                        "INSERT INTO items(id,server,name) VALUES(41,'RU1','Jacket');"
                        "INSERT INTO prices(item_id,price,ts) VALUES"
                        "(41,100,'2026-01-01T09:00'),(41,125,'2026-01-01T12:00'),"
                        "(41,130,'2026-01-02T12:00');"
                        "INSERT INTO purchases(id,item_id,name,buy_price,bought_at) "
                        "VALUES(7,41,'Jacket',80,'2026-01-01T13:00');"
                    )
                finally:
                    connection.close()

                db.init()

                self.assertEqual(db.names("RU1"), {41: "Jacket"})
                self.assertEqual(db.history(41, 10000), [
                    ("2026-01-01T12:00", 125),
                    ("2026-01-02T12:00", 130),
                ])
                self.assertEqual(db.q("SELECT id,item_id FROM purchases"), [(7, 41)])
                self.assertEqual(
                    db.q("SELECT identity_key FROM items WHERE id=41"),
                    [("name:Jacket",)],
                )
                db.init()
                self.assertEqual(db.q("PRAGMA foreign_key_check"), [])
                db.upsert("RU1", {
                    "name": "Jacket", "_identity_key": "source:variant",
                    "price": 200, "date": "2026-01-03T12:00",
                })
                self.assertEqual(len(db.q("SELECT id FROM items WHERE server='RU1'")), 2)
            finally:
                db.FILE = original_file

    def test_repeated_same_day_refresh_updates_snapshot_without_inflating_count(self):
        original_file = db.FILE
        with tempfile.TemporaryDirectory() as tmp:
            db.FILE = os.path.join(tmp, "daily.db")
            try:
                db.init()
                self.config.update(server="RU1")
                self.config["source"] = {
                    "mode": "majestic",
                    "url": provider.MAJESTIC_URL_TEMPLATE,
                }

                def source_page(price):
                    payload = {
                        "serverId": "RU1",
                        "data": {
                            "serverId": "RU1",
                            "clothesStatistics": [{
                                "itemName": "Jacket", "averagePrice": price, "soldCount": 4,
                                "gender": 0, "component": 1, "drawable": 10,
                                "texture": 0, "isProp": 0,
                            }],
                        },
                    }
                    return f"<script>window.__DATA__={json.dumps(payload)};</script>"

                with patch("provider._get", side_effect=[source_page(100), source_page(120)]), \
                     patch("provider.wiki_images.load_catalog", return_value=({}, None)):
                    provider.refresh(self.config)
                    provider.refresh(self.config)

                iid = next(iter(db.names("RU1")))
                snapshots = db.history(iid, 7)
                self.assertEqual(len(snapshots), 1)
                self.assertEqual(snapshots[0][1], 120)
                self.assertEqual(db.stats(iid, 7), (120, 120, 1))
                self.assertEqual(db.q("SELECT COUNT(*) FROM prices WHERE item_id=?", (iid,)), [(1,)])
            finally:
                db.FILE = original_file

    def test_low_sales_count_is_marked_as_low_confidence(self):
        self.assertEqual(db.confidence_label(0), " — мало данных")
        self.assertEqual(db.confidence_label(2), " — мало данных")
        self.assertEqual(db.confidence_label(3), "")
        self.assertEqual(db.confidence_label(None), "")

    def test_refresh_populates_catalog_cache_with_one_bulk_write(self):
        original_file = db.FILE
        with tempfile.TemporaryDirectory() as tmp:
            db.FILE = os.path.join(tmp, "cache.db")
            try:
                db.init()
                self.config.update(server="RU1")
                self.config["source"] = {
                    "mode": "majestic",
                    "url": provider.MAJESTIC_URL_TEMPLATE,
                }
                payload = {
                    "serverId": "RU1",
                    "data": {
                        "serverId": "RU1",
                        "clothesStatistics": [
                            {"itemName": f"Item {i}", "averagePrice": 100+i}
                            for i in range(100)
                        ],
                    },
                }
                with patch("provider._get", return_value=f"<script>window.__DATA__={json.dumps(payload)};</script>"), \
                     patch("provider.wiki_images.load_catalog", return_value=({}, None)):
                    message = provider.refresh(self.config)

                self.assertIn("записей: 100", message)
                rows = db.catalog_rows("RU1", 30)
                self.assertEqual(len(rows), 100)
                self.assertEqual(db.latest_price(rows[0][0]), 100)
            finally:
                db.FILE = original_file


if __name__ == "__main__":
    unittest.main()
