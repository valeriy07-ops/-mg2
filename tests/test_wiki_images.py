import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import db
import image_cache
import wiki_images


IMAGE_URL = "https://cdn.majestic-files.net/public/master/static/clothesImages/item.webp"
CARD = f"""
<div class="group relative">
  <img src="{IMAGE_URL}" alt="White jacket">
  <button>0 11 2887 0 0</button>
</div>
"""


def catalog_page(identifier, links=(), current=1, total=1):
    id_text = " ".join(map(str, identifier))
    anchors = "".join(f'<a href="{link}">category</a>' for link in links)
    return (
        f'<div class="group relative"><img src="{IMAGE_URL}" alt="White jacket">'
        f"<button>{id_text}</button></div>{anchors}<p>Page {current} of {total}</p>"
    ).encode("utf-8")


class WikiImageTests(unittest.TestCase):
    def test_public_wiki_image_is_keyed_by_exact_five_part_identifier(self):
        images = wiki_images.parse_catalog(CARD)

        self.assertEqual(images, {(0, 11, 2887, 0, 0): IMAGE_URL})

    def test_parser_rejects_an_untrusted_image_host(self):
        html = CARD.replace("cdn.majestic-files.net", "images.example.org")

        with self.assertRaises(wiki_images.WikiCatalogError):
            wiki_images.parse_catalog(html)

    def test_wiki_index_is_persisted_and_reused_until_expiry(self):
        original_file = db.FILE
        with tempfile.TemporaryDirectory() as tmp:
            db.FILE = os.path.join(tmp, "images.db")
            try:
                db.init()
                with patch("wiki_images._discover_catalog", return_value=(
                    {(0, 11, 2887, 0, 0): IMAGE_URL}, [], 1, 1
                )) as discover:
                    first, first_warning = wiki_images.load_catalog()
                    second, second_warning = wiki_images.load_catalog()

                self.assertEqual(first, second)
                self.assertIsNone(first_warning)
                self.assertIsNone(second_warning)
                discover.assert_called_once()
            finally:
                db.FILE = original_file

    def test_partial_index_is_cached_briefly_and_reported_as_partial(self):
        original_file = db.FILE
        with tempfile.TemporaryDirectory() as tmp:
            db.FILE = os.path.join(tmp, "partial-images.db")
            try:
                db.init()
                with patch("wiki_images._discover_catalog", return_value=(
                    {(0, 11, 2887, 0, 0): IMAGE_URL}, ["page 2 unavailable"], 2, 1
                )) as discover:
                    first, first_warning = wiki_images.load_catalog()
                    second, second_warning = wiki_images.load_catalog()

                self.assertEqual(first, second)
                self.assertIn("partial", first_warning)
                self.assertIn("partial", second_warning)
                discover.assert_called_once()
            finally:
                db.FILE = original_file

    def test_discovery_follows_linked_genders_categories_and_public_pagination(self):
        male = "https://wiki.gta5majestic.com/en/clothes/male"
        female = "https://wiki.gta5majestic.com/en/clothes/female"
        male_top = male + "/top"
        female_top = female + "/top"
        pages = {
            male: catalog_page((0, 11, 2887, 0, 0),
                               ("/en/clothes/male/top", "/en/clothes/female"), total=2),
            female: catalog_page((1, 11, 2887, 0, 0), ("/en/clothes/female/top",)),
            male_top: catalog_page((0, 11, 2886, 0, 0)),
            female_top: catalog_page((1, 11, 2886, 0, 0)),
            male + "?page=2": catalog_page((0, 11, 2885, 0, 0), current=2, total=2),
        }
        with patch("wiki_images._request_page", side_effect=lambda url: pages[url]) as request_page:
            images, failed, page_count, route_count = wiki_images._discover_catalog()

        self.assertEqual(
            set(images),
            {
                (0, 11, 2887, 0, 0),
                (1, 11, 2887, 0, 0),
                (0, 11, 2886, 0, 0),
                (1, 11, 2886, 0, 0),
                (0, 11, 2885, 0, 0),
            },
        )
        self.assertFalse(failed)
        self.assertEqual((page_count, route_count), (5, 4))
        self.assertIn(male + "?page=2", [call.args[0] for call in request_page.call_args_list])

    def test_downloaded_webp_is_cached_for_reuse(self):
        payload = b"RIFF0000WEBPsample"
        response = Mock(
            url=IMAGE_URL,
            headers={"Content-Type": "image/webp"},
        )
        response.iter_content.return_value = iter([payload])
        response.raise_for_status.return_value = None

        with tempfile.TemporaryDirectory() as tmp:
            with patch("image_cache.requests.get", return_value=response) as get:
                cached_path = image_cache.cache_image(IMAGE_URL, tmp)
                second_path = image_cache.cache_image(IMAGE_URL, tmp)

            self.assertEqual(cached_path, second_path)
            with open(cached_path, "rb") as cached:
                self.assertEqual(cached.read(), payload)
            get.assert_called_once()

    def test_image_cache_rejects_urls_outside_verified_cdn(self):
        with self.assertRaisesRegex(ValueError, "verified public"):
            image_cache.cache_image("https://example.org/item.webp")

    def test_image_cache_allows_observed_eu_cdn_redirect(self):
        url = "https://cdn-eu.majestic-files.net/public/master/static/clothesImages/item.webp"
        response = Mock(
            url=url,
            headers={"Content-Type": "image/webp"},
        )
        response.iter_content.return_value = iter([b"RIFF0000WEBPsample"])
        response.raise_for_status.return_value = None
        with tempfile.TemporaryDirectory() as tmp:
            with patch("image_cache.requests.get", return_value=response):
                cached_path = image_cache.cache_image(IMAGE_URL, tmp)
            self.assertTrue(os.path.isfile(cached_path))

    def test_image_cache_rejects_redirect_to_unknown_host(self):
        response = Mock(
            url="https://images.example.org/item.webp",
            headers={"Content-Type": "image/webp"},
        )
        response.raise_for_status.return_value = None
        with tempfile.TemporaryDirectory() as tmp:
            with patch("image_cache.requests.get", return_value=response):
                with self.assertRaisesRegex(ValueError, "redirected outside"):
                    image_cache.cache_image(IMAGE_URL, tmp)


if __name__ == "__main__":
    unittest.main()
