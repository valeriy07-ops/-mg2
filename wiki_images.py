import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

import db


WIKI_ROOT = "https://wiki.gta5majestic.com/en/clothes"
WIKI_HOST = "wiki.gta5majestic.com"
CDN_HOST = "cdn.majestic-files.net"
CDN_HOSTS = frozenset((CDN_HOST, "cdn-eu.majestic-files.net"))
CDN_PATH = "/public/master/static/clothesImages/"
CACHE_KEY = "wiki_clothing_images_all_pages"
CACHE_TTL_SECONDS = 7 * 24 * 60 * 60
PARTIAL_CACHE_TTL_SECONDS = 15 * 60
PAGE_WORKERS = 4
MAX_CATALOG_PAGES = 100
MAX_PAGE_BYTES = 8 * 1024 * 1024
IDENTIFIER_FIELDS = ("gender", "component", "drawable", "texture", "isProp")
IDENTIFIER_PATTERN = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")
CLOTHING_ROUTE = re.compile(r"^/en/clothes/(male|female)(?:/[a-z-]+)?/?$")
PAGE_COUNT_PATTERN = re.compile(r"\bPage\s+(\d+)\s+of\s+(\d+)\b", re.IGNORECASE)


class WikiCatalogError(Exception):
    pass


class WikiPageError(WikiCatalogError):
    pass


def is_public_image_url(url):
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname in CDN_HOSTS
        and parsed.path.startswith(CDN_PATH)
        and parsed.path.lower().endswith(".webp")
        and not parsed.query
        and not parsed.fragment
    )


def _parse_html(content):
    soup = BeautifulSoup(content, "html.parser")
    images = {}
    ambiguous = set()
    for label in soup.find_all("button"):
        match = IDENTIFIER_PATTERN.fullmatch(label.get_text(" ", strip=True))
        if not match:
            continue
        card = label.find_parent(lambda tag: tag.name == "div" and "group" in tag.get("class", []))
        if card is None:
            continue
        image = next(
            (img for img in card.select("img[src]") if img.get("alt", "").strip()
             and is_public_image_url(img["src"])),
            None,
        )
        if image is None:
            continue
        identifier = tuple(map(int, match.groups()))
        url = image["src"]
        if identifier in images and images[identifier] != url:
            ambiguous.add(identifier)
        else:
            images[identifier] = url
    for identifier in ambiguous:
        images.pop(identifier, None)
    links = set()
    for anchor in soup.select("a[href]"):
        href = anchor.get("href", "")
        parsed = urlparse(href)
        if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
            continue
        if CLOTHING_ROUTE.fullmatch(parsed.path):
            links.add(parsed.path.rstrip("/"))
    page_text = soup.get_text(" ", strip=True)
    page_match = PAGE_COUNT_PATTERN.search(page_text)
    current_page, total_pages = map(int, page_match.groups()) if page_match else (None, None)
    return images, links, current_page, total_pages


def parse_catalog(html):
    images, _, _, _ = _parse_html(html)
    if not images:
        raise WikiCatalogError("No unambiguous clothing IDs with public images were found.")
    return images


def _request_page(url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != WIKI_HOST or not CLOTHING_ROUTE.fullmatch(parsed.path):
        raise WikiPageError("Wiki catalog URL is outside the discovered public clothing routes.")
    query = parse_qs(parsed.query, strict_parsing=True) if parsed.query else {}
    if query and (set(query) != {"page"} or len(query["page"]) != 1
                  or not query["page"][0].isdigit() or int(query["page"][0]) < 2):
        raise WikiPageError("Wiki catalog pagination URL is not supported.")
    try:
        response = requests.get(url, timeout=25, headers={"User-Agent": "Perekup/0.1"}, stream=True)
        response.raise_for_status()
        chunks = []
        size = 0
        for chunk in response.iter_content(64 * 1024):
            if not chunk:
                continue
            size += len(chunk)
            if size > MAX_PAGE_BYTES:
                raise WikiPageError("Wiki catalog page exceeds the 8 MiB response limit.")
            chunks.append(chunk)
        content = b"".join(chunks)
        response_url = urlparse(response.url)
        if response_url.hostname != WIKI_HOST or not CLOTHING_ROUTE.fullmatch(response_url.path):
            raise WikiPageError("Wiki catalog page redirected outside the discovered clothing routes.")
        return content
    except WikiPageError:
        raise
    except requests.exceptions.RequestException as exc:
        raise WikiPageError(f"Wiki catalog page could not be loaded: {exc}") from exc
    finally:
        if "response" in locals():
            response.close()


def _discover_catalog():
    root_pages = {}
    root_routes = {f"{WIKI_ROOT}/male", f"{WIKI_ROOT}/female"}
    discovered_routes = set(root_routes)
    for url in sorted(discovered_routes):
        content = _request_page(url)
        images, links, current_page, total_pages = _parse_html(content)
        if current_page != 1 or total_pages is None:
            raise WikiPageError(f"Could not verify pagination on public Wiki page {url}.")
        root_pages[url] = (images, total_pages)
        discovered_routes.update(urljoin(f"https://{WIKI_HOST}", link) for link in links)

    route_pages = {url: value[1] for url, value in root_pages.items()}
    pending = {}
    failed = []
    category_routes = sorted(discovered_routes - root_routes)
    with ThreadPoolExecutor(max_workers=PAGE_WORKERS) as executor:
        futures = {executor.submit(_request_page, url): url for url in category_routes}
        for future in as_completed(futures):
            url = futures[future]
            try:
                content = future.result()
                images, _, current_page, total_pages = _parse_html(content)
                if current_page != 1 or total_pages is None:
                    raise WikiPageError(f"Could not verify pagination on public Wiki page {url}.")
                root_pages[url] = (images, total_pages)
                route_pages[url] = total_pages
            except WikiPageError as exc:
                failed.append(f"{url}: {exc}")
    for url in sorted(route_pages):
        total_pages = route_pages[url]
        for page_number in range(2, total_pages + 1):
            page_url = f"{url}?{urlencode({'page': page_number})}"
            pending[page_url] = url
    page_count = len(root_routes) + len(category_routes) + len(pending)
    if page_count > MAX_CATALOG_PAGES:
        raise WikiPageError(
            f"Wiki lists more than the safe limit of {MAX_CATALOG_PAGES} public catalog pages."
        )

    images = {}
    ambiguous = set()
    for page_images, _ in root_pages.values():
        _merge_images(images, ambiguous, page_images)
    if pending:
        with ThreadPoolExecutor(max_workers=PAGE_WORKERS) as executor:
            futures = {executor.submit(_request_page, url): url for url in pending}
            for future in as_completed(futures):
                url = futures[future]
                try:
                    content = future.result()
                    page_images, _, current_page, total_pages = _parse_html(content)
                    expected = int(parse_qs(urlparse(url).query)["page"][0])
                    route_url = pending[url]
                    if current_page != expected or total_pages != route_pages[route_url]:
                        raise WikiPageError(f"Wiki returned unexpected pagination data for {url}.")
                    _merge_images(images, ambiguous, page_images)
                except WikiPageError as exc:
                    failed.append(f"{url}: {exc}")
    for identifier in ambiguous:
        images.pop(identifier, None)
    if not images:
        raise WikiCatalogError("No unambiguous clothing images were found in the public Wiki pages.")
    return images, failed, page_count, len(discovered_routes)


def _merge_images(images, ambiguous, page_images):
    for identifier, url in page_images.items():
        if identifier in images and images[identifier] != url:
            ambiguous.add(identifier)
        else:
            images[identifier] = url


def _read_cache():
    cached = db.get_meta(CACHE_KEY)
    if not cached:
        return {}, 0, False
    try:
        data = json.loads(cached)
        if not isinstance(data, dict) or not isinstance(data.get("images"), dict):
            raise ValueError("Invalid cached image catalog.")
        fetched_at = int(data["fetched_at"])
        complete = data.get("complete", True) is True
        images = {
            tuple(map(int, key.split(","))): url
            for key, url in data["images"].items()
            if len(key.split(",")) == 5 and is_public_image_url(url)
        }
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return {}, 0, False
    return images, fetched_at, complete


def load_catalog():
    cached_images, fetched_at, cache_complete = _read_cache()
    cache_ttl = CACHE_TTL_SECONDS if cache_complete else PARTIAL_CACHE_TTL_SECONDS
    if cached_images and time.time() - fetched_at < cache_ttl:
        warning = None if cache_complete else "Wiki image list is partial; some item photos may be missing."
        return cached_images, warning
    try:
        images, failed, page_count, route_count = _discover_catalog()
    except WikiCatalogError as exc:
        if cached_images:
            return cached_images, f"Wiki image list unavailable; using cached images: {exc}"
        return {}, f"Wiki image list unavailable: {exc}"
    if failed:
        if cached_images:
            refreshed_images = images
            images, ambiguous = dict(cached_images), set()
            _merge_images(images, ambiguous, refreshed_images)
            for identifier in ambiguous:
                images.pop(identifier, None)
    fetched_at = int(time.time())
    cached = {
        "fetched_at": fetched_at,
        "complete": not failed,
        "images": {",".join(map(str, key)): url for key, url in images.items()},
    }
    db.set_meta(CACHE_KEY, json.dumps(cached))
    warning = (
        f"Wiki image list partial: {len(failed)} of {page_count} pages failed across "
        f"{route_count} linked routes."
    ) if failed else None
    return images, warning
