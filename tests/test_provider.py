import json
import os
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

    @patch("provider.db.upsert")
    @patch("provider.requests.get")
    def test_refresh_imports_json_for_selected_server(self, get, upsert):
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
        row = upsert.call_args.args[1]
        self.assertEqual((row["name"], row["price"]), ("Jacket", 1250))
        self.assertEqual(row["link"], "https://catalog.example/jacket")

    @patch("provider.db.upsert")
    @patch("provider.requests.get")
    def test_refresh_imports_ordinary_html(self, get, upsert):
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

        self.assertEqual(upsert.call_args.args[1]["name"], "Jacket")
        self.assertEqual(upsert.call_args.args[1]["price"], 1250)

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
                db.upsert("Memphis", {"name": "Jacket", "price": 100, "date": "2026-01-01T00:00"})
                db.upsert("Oasis", {"name": "Jacket", "price": 200, "date": "2026-01-01T00:00"})
                memphis_id = db.names("Memphis")
                oasis_id = db.names("Oasis")

                self.assertNotEqual(next(iter(memphis_id)), next(iter(oasis_id)))
                self.assertEqual(db.stats(next(iter(memphis_id)), 10000)[0], 100)
                self.assertEqual(db.stats(next(iter(oasis_id)), 10000)[0], 200)
            finally:
                db.FILE = original_file


if __name__ == "__main__":
    unittest.main()
