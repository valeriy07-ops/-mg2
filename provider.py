import datetime as dt
import json
import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from soupsieve.util import SelectorSyntaxError

import db


class CatalogError(Exception):
    """A user-actionable catalog import error."""


class CatalogNetworkError(CatalogError):
    pass


class UnsupportedPageError(CatalogError):
    pass


class VerificationRequiredError(CatalogError):
    pass


CHALLENGE_MARKERS = (
    "captcha",
    "verify you are human",
    "checking your browser",
    "browser verification",
    "security check",
    "cloudflare",
    "cf-chl-",
    "проверка браузера",
    "подтвердите, что вы человек",
    "проверка безопасности",
)


def parse_price(s):
    s = re.sub(r"[.,]\d{1,2}(?!\d)\s*\D*$", "", str(s))
    d = re.sub(r"\D", "", s)
    return int(d) if d else None


def parse_date(s):
    try:
        if isinstance(s, (int, float)):
            d = dt.datetime.fromtimestamp(s / 1000 if s > 1e11 else s)
        elif "." in s[:5]:
            d = dt.datetime.strptime(s[:10], "%d.%m.%Y")
        else:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
        return d.isoformat(timespec="minutes")
    except Exception:
        return dt.date.today().isoformat() + "T00:00"


def _get(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise UnsupportedPageError("Укажите полный HTTP(S) URL каталога.")
    try:
        response = requests.get(url, timeout=20, headers={"User-Agent": "Perekup/0.1"})
    except requests.exceptions.RequestException as exc:
        raise CatalogNetworkError(f"Сетевая ошибка при загрузке каталога: {exc}") from exc

    body = response.text
    lowered = body.lower()
    if any(marker in lowered for marker in CHALLENGE_MARKERS) or response.status_code in (401, 403, 429):
        raise VerificationRequiredError(
            "Каталог требует проверки браузера или ограничивает автоматический доступ. "
            "Обход проверок не выполняется; используйте открытый API или экспорт."
        )
    if response.status_code >= 400:
        raise CatalogNetworkError(f"Сайт вернул HTTP {response.status_code} при загрузке каталога.")
    return body


def _rows(src, url):
    mode = src.get("mode", "json")
    if mode == "json":
        try:
            data = json.loads(_get(url))
        except json.JSONDecodeError as exc:
            raise UnsupportedPageError("Ответ не является корректным JSON. Проверьте формат каталога.") from exc
        items_path = src.get("items_path", "")
        fields = src.get("fields", {})
        if not isinstance(items_path, str) or not isinstance(fields, dict):
            raise UnsupportedPageError("Параметры JSON items_path и fields настроены неверно.")
        try:
            for key in filter(None, items_path.split(".")):
                data = data[key]
        except (KeyError, IndexError, TypeError) as exc:
            raise UnsupportedPageError("Путь items_path не найден в JSON-ответе.") from exc
        if not isinstance(data, list):
            raise UnsupportedPageError("По указанному items_path ожидался список товаров.")
        for item in data:
            if not isinstance(item, dict):
                raise UnsupportedPageError("Список JSON должен содержать объекты товаров.")
            yield {key: item.get(source_key) for key, source_key in fields.items()}
        return

    if mode != "html":
        raise UnsupportedPageError(f"Неподдерживаемый формат каталога: {mode}. Выберите JSON или HTML.")

    try:
        soup = BeautifulSoup(_get(url), "html.parser")
        selector = src.get("row", "")
        selectors = src.get("selectors", {})
        if not isinstance(selector, str) or not isinstance(selectors, dict):
            raise UnsupportedPageError("HTML-селекторы row и selectors настроены неверно.")
        elements = soup.select(selector) if selector else []
        for element in elements:
            row = {}
            for key, selector_spec in selectors.items():
                if not isinstance(selector_spec, str):
                    raise UnsupportedPageError("HTML-селекторы должны быть строками.")
                css, _, attr = selector_spec.partition("@")
                node = element.select_one(css)
                row[key] = (node.get(attr) if attr else node.get_text(strip=True)) if node else None
            yield row
    except CatalogError:
        raise
    except SelectorSyntaxError as exc:
        raise UnsupportedPageError(f"Некорректный HTML-селектор: {exc}") from exc


def refresh(cfg):
    src, server, count = cfg["source"], cfg["server"], 0
    if not src.get("url"):
        return "Укажите URL каталога в настройках"
    url = src["url"].replace("{server}", server)
    rows = _rows(src, url)
    for row in rows:
        price = parse_price(row.get("price") or "")
        name = row.get("name")
        if not isinstance(name, str) or not name.strip() or price is None:
            continue
        if row.get("server") and str(row["server"]).casefold() != server.casefold():
            continue
        row.update(name=name.strip(), price=price, date=parse_date(row.get("date") or ""))
        for key in ("link", "image"):
            if row.get(key):
                row[key] = urljoin(url, row[key])
        db.upsert(server, row)
        count += 1
    if count:
        return f"Обновлено {dt.datetime.now():%H:%M}, записей: {count}"
    raise UnsupportedPageError(
        "Не найдены товары с названием и ценой. Проверьте формат ответа и поля/селекторы каталога."
    )
